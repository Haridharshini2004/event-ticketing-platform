import uuid
from decimal import Decimal

from sqlalchemy import case, func, select, update
from sqlalchemy.dialects.postgresql import insert

from src.core.db import DbSession
from src.ledger.models import LedgerAccount, LedgerEntry


class LedgerAccountRepository:
    @staticmethod
    def get_or_create(
        db: DbSession,
        owner_type: str,
        owner_id: uuid.UUID | None = None,
        name: str | None = None,
    ) -> LedgerAccount:
        db.execute(
            insert(LedgerAccount)
            .values(owner_type=owner_type, owner_id=owner_id, name=name)
            .on_conflict_do_nothing()
        )
        return db.scalars(
            select(LedgerAccount).where(
                LedgerAccount.owner_type == owner_type,
                LedgerAccount.owner_id == owner_id,
                LedgerAccount.name == name,
            )
        ).one()

    @staticmethod
    def lock(db: DbSession, *accounts: LedgerAccount) -> None:
        # Fixed (id) order so concurrent postings can't deadlock.
        db.execute(
            select(LedgerAccount.id)
            .where(LedgerAccount.id.in_([acc.id for acc in accounts]))
            .order_by(LedgerAccount.id)
            .with_for_update(key_share=True)
        )

    @staticmethod
    def apply(db: DbSession, account_id: uuid.UUID, delta: Decimal) -> Decimal:
        """Moves the running balance and returns the new value, in one
        statement (the row is already locked by `lock`)."""
        return db.execute(
            update(LedgerAccount).where(LedgerAccount.id == account_id)
            .values(balance=LedgerAccount.balance + delta)
            .returning(LedgerAccount.balance)
        ).scalar_one()

    @staticmethod
    def get_by_id(db: DbSession, account_id: uuid.UUID) -> LedgerAccount | None:
        return db.get(LedgerAccount, account_id)


class LedgerEntryRepository:
    @staticmethod
    def create(
        db: DbSession,
        account_id: uuid.UUID,
        transaction_id: uuid.UUID,
        direction: str,
        amount: Decimal,
        balance_after: Decimal,
    ) -> LedgerEntry:
        entry = LedgerEntry(
            account_id=account_id,
            transaction_id=transaction_id,
            direction=direction,
            amount=amount,
            balance_after=balance_after,
        )
        db.add(entry)
        db.flush()

        return entry

    @staticmethod
    def get_balance(db: DbSession, account_id: uuid.UUID) -> Decimal:
        """O(1): the running balance on the account row."""
        return db.scalar(select(LedgerAccount.balance).where(LedgerAccount.id == account_id))

    @staticmethod
    def sum_entries(db: DbSession, account_id: uuid.UUID) -> Decimal:
        """O(entries): recomputes from history. For consistency checks only."""
        signed = case(
            (LedgerEntry.direction == "credit", LedgerEntry.amount),
            else_=-LedgerEntry.amount,
        )
        return db.scalar(
            select(func.coalesce(func.sum(signed), Decimal("0.00")))
            .where(LedgerEntry.account_id == account_id)
        )

    @staticmethod
    def get_for_account(
        db: DbSession, account_id: uuid.UUID, limit: int, offset: int
    ) -> list[LedgerEntry]:
        return list(db.scalars(
            select(LedgerEntry)
            .where(LedgerEntry.account_id == account_id)
            .order_by(LedgerEntry.created_at, LedgerEntry.id)
            .limit(limit).offset(offset)
        ))

    @staticmethod
    def exists_for_transaction_and_account(
        db: DbSession, transaction_id: uuid.UUID, account_id: uuid.UUID
    ) -> bool:
        return db.scalar(
            select(LedgerEntry.id)
            .where(
                LedgerEntry.transaction_id == transaction_id,
                LedgerEntry.account_id == account_id,
            )
            .limit(1)
        ) is not None
