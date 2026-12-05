import uuid
from decimal import Decimal

from src.account.repositories import UserRepository
from src.audit import service as audit
from src.core.db import DbSession, atomic_transaction
from src.core.exceptions import InternalInvariantError, NotFoundException
from src.core.models import DataLookup
from src.core.repositories import DataLookupRepository
from src.event.enums import TRANSACTION_PAYMENT_STATUS_TYPE, TransactionPaymentStatuses
from src.event.models.event import Event
from src.event.models.reservation import Transaction
from src.event.repositories.event import EventRepository
from src.event.repositories.transaction import TransactionRepository
from src.ledger.models import LedgerAccount
from src.ledger.repositories import LedgerAccountRepository, LedgerEntryRepository
from src.ledger.schemas import LedgerEntryResponseSchema, PayoutResponseSchema

PLATFORM_CLEARING_ACCOUNT = "platform_clearing"
# Every purchase credits the clearing account and locks its row, so one
# clearing row would serialize all purchases platform-wide. It's split into
# shards chosen by transaction id; the platform's clearing balance is their
# sum. (Hot-account sharding, as payment ledgers do.)
CLEARING_SHARDS = 8


def clearing_account_name(transaction_id: uuid.UUID) -> str:
    # Must match the SQL in migration 3d5b9e2f7c41: last byte of the uuid.
    return f"{PLATFORM_CLEARING_ACCOUNT}:{transaction_id.bytes[15] % CLEARING_SHARDS}"
PLATFORM_REVENUE_ACCOUNT = "platform_revenue"

# A flat platform fee taken out of the organizer's payout; kept as a
# module constant rather than a setting since changing it doesn't affect
# any already-settled payout (each one is recorded with the fee it was
# actually charged, via its own ledger entries).
PLATFORM_FEE_RATE = Decimal("0.05")


class LedgerService:
    @staticmethod
    def _write_paired_entries(
        db: DbSession,
        transaction_id: uuid.UUID,
        debit_account: LedgerAccount,
        credit_account: LedgerAccount,
        amount: Decimal,
    ) -> None:
        debit_balance = LedgerAccountRepository.apply(db, debit_account.id, -amount)
        credit_balance = LedgerAccountRepository.apply(db, credit_account.id, amount)

        LedgerEntryRepository.create(
            db, debit_account.id, transaction_id, "debit", amount, debit_balance
        )
        LedgerEntryRepository.create(
            db, credit_account.id, transaction_id, "credit", amount, credit_balance
        )

    @classmethod
    def record_purchase(cls, db: DbSession, transaction: Transaction) -> None:
        """Debits the customer, credits the platform's clearing account —
        money the platform now holds on the organizer's behalf until a
        payout settles it. Called from ReservationService.purchase_tickets
        inside the *same* atomic_transaction block as the purchase, so a
        completed transaction can never exist without its ledger entries."""
        customer_account = LedgerAccountRepository.get_or_create(
            db, owner_type="customer", owner_id=transaction.user_id
        )
        clearing_account = LedgerAccountRepository.get_or_create(
            db, owner_type="platform", name=clearing_account_name(transaction.id)
        )

        LedgerAccountRepository.lock(db, customer_account, clearing_account)
        cls._write_paired_entries(
            db, transaction.id, customer_account, clearing_account, transaction.amount
        )

    @classmethod
    def settle_organizer_payout(
        cls, db: DbSession, event_id: uuid.UUID, requesting_user_id: uuid.UUID
    ) -> PayoutResponseSchema:
        """Settles every completed-but-unpaid transaction for one event:
        moves each transaction's amount out of the platform's clearing
        account into the organizer's account, minus a platform fee credited
        to the platform's revenue account. Idempotent per transaction — a
        transaction already credited to the organizer is skipped, so
        calling this twice doesn't double-pay."""
        event: Event | None = EventRepository.get_event(db, event_id)
        if not event:
            raise NotFoundException("Event not found.")

        if event.organizer_id != requesting_user_id:
            raise NotFoundException("Event not found.")

        completed_status: DataLookup | None = DataLookupRepository.get_status_by_type(
            db,
            TRANSACTION_PAYMENT_STATUS_TYPE,
            TransactionPaymentStatuses.COMPLETED.value,
        )
        if not completed_status:
            raise InternalInvariantError(
                "TransactionPaymentStatuses.COMPLETED DataLookup not found."
            )

        transactions: list[Transaction] = (
            TransactionRepository.get_completed_transactions_for_event(
                db, event_id, completed_status.id
            )
        )

        total_payout = Decimal("0")
        total_fee = Decimal("0")
        settled_count = 0

        with atomic_transaction(db):
            clearing_shards = {
                name: LedgerAccountRepository.get_or_create(db, owner_type="platform", name=name)
                for name in {clearing_account_name(t.id) for t in transactions}
            }
            organizer_account = LedgerAccountRepository.get_or_create(
                db, owner_type="organizer", owner_id=event.organizer_id
            )
            revenue_account = LedgerAccountRepository.get_or_create(
                db, owner_type="platform", name=PLATFORM_REVENUE_ACCOUNT
            )
            # Held until commit, so concurrent payouts can't both pay.
            LedgerAccountRepository.lock(
                db, *clearing_shards.values(), organizer_account, revenue_account
            )

            for transaction in transactions:
                # Re-read under the account locks: a refund that committed
                # after the list was fetched must not be paid out.
                db.refresh(transaction)
                if transaction.payment_status_id != completed_status.id:
                    continue
                if LedgerEntryRepository.exists_for_transaction_and_account(
                    db, transaction.id, organizer_account.id
                ):
                    continue

                fee = (transaction.amount * PLATFORM_FEE_RATE).quantize(Decimal("0.01"))
                payout_amount = transaction.amount - fee
                clearing_account = clearing_shards[clearing_account_name(transaction.id)]

                cls._write_paired_entries(
                    db, transaction.id, clearing_account, organizer_account, payout_amount
                )
                cls._write_paired_entries(
                    db, transaction.id, clearing_account, revenue_account, fee
                )

                total_payout += payout_amount
                total_fee += fee
                settled_count += 1

            if settled_count:
                audit.record(db, "payout.settled", actor_id=requesting_user_id,
                             target_type="event", target_id=event_id,
                             details={"transactions": settled_count,
                                      "payout": str(total_payout), "fee": str(total_fee)})

        return PayoutResponseSchema(
            event_id=event_id,
            settled_transaction_count=settled_count,
            total_payout_amount=total_payout,
            total_platform_fee=total_fee,
        )

    @staticmethod
    def _check_access(db: DbSession, account_id: uuid.UUID, user_id: uuid.UUID) -> None:
        account = LedgerAccountRepository.get_by_id(db, account_id)
        user = UserRepository.get_user_by_id(db, user_id)
        if not account or not (account.owner_id == user_id or user.is_superuser):
            raise NotFoundException("Ledger account not found.")

    @staticmethod
    def get_balance(
        db: DbSession, account_id: uuid.UUID, user_id: uuid.UUID
    ) -> Decimal:
        LedgerService._check_access(db, account_id, user_id)

        return LedgerEntryRepository.get_balance(db, account_id)

    @staticmethod
    def get_entries(
        db: DbSession, account_id: uuid.UUID, user_id: uuid.UUID,
        limit: int, offset: int,
    ) -> list[LedgerEntryResponseSchema]:
        LedgerService._check_access(db, account_id, user_id)

        entries = LedgerEntryRepository.get_for_account(db, account_id, limit, offset)
        return [LedgerEntryResponseSchema.model_validate(e) for e in entries]
