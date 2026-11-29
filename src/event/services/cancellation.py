"""Cancelling bookings and events.

Rules
- A buyer can cancel an unpaid hold any time (seats go back on sale), and a
  paid booking for a full refund until CANCELLATION_CUTOFF_HOURS before the
  event, unless they've already been checked in.
- An organizer can cancel an event: no new bookings, every hold is released,
  and every paid booking is refunded in full, whatever the cutoff.

Money
- The gateway refund happens inside the same database transaction that
  records it, under the reservation's row lock (the same lock payment and
  check-in take), so a booking can't be refunded twice, refunded while being
  scanned in, or paid for while being cancelled. If the gateway call fails,
  nothing is recorded and the caller can retry.
- Ledger: refunding before the organizer was paid out reverses
  clearing -> customer. After a payout, the money is clawed back from the
  organizer and the platform fee account, in the same proportions it went
  out. Either way every entry is paired, so the ledger stays balanced.
"""
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from redis.exceptions import RedisError
from sqlalchemy import select

from src.audit import service as audit
from src.core import cache
from src.core.config import settings
from src.core.db import DbSession, atomic_transaction
from src.core.exceptions import (
    BadRequestException,
    IdempotencyConflictException,
    InternalInvariantError,
    NotFoundException,
)
from src.core.logger import logger
from src.core.metrics import PAYMENTS, REDIS_DEGRADED
from src.core.repositories import DataLookupRepository
from src.event import live
from src.event.cache_keys import EVENT_LIST, event_namespace
from src.event.enums import (
    RESERVATION_STATUS_TYPE,
    TRANSACTION_PAYMENT_STATUS_TYPE,
    ReservationStatuses,
    TransactionPaymentStatuses,
)
from src.event.models.event import Event
from src.event.models.reservation import Reservation, Transaction
from src.event.repositories.event import TicketTypeRepository
from src.event.repositories.reservation import ReservationRepository
from src.event.repositories.ticket import TicketRepository
from src.event.services.stock import StockService
from src.ledger.models import LedgerAccount
from src.ledger.repositories import LedgerAccountRepository, LedgerEntryRepository
from src.ledger.services import (
    PLATFORM_FEE_RATE,
    PLATFORM_REVENUE_ACCOUNT,
    LedgerService,
    clearing_account_name,
)
from src.payment.models import PaymentOrder
from src.payment.razorpay import RazorpayClient
from src.promo.service import PromoService
from src.webhook.services import WebhookService
from src.webhook.tasks import enqueue as enqueue_webhooks


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _status(db: DbSession, type_: str, value: str):
    row = DataLookupRepository.get_status_by_type(db, type_, value)
    if not row:
        raise InternalInvariantError(f"DataLookup {value} missing.")
    return row


def refund_deadline(event: Event) -> datetime:
    return event.start_time - timedelta(hours=settings.CANCELLATION_CUTOFF_HOURS)


class CancellationService:
    # --- buyer -------------------------------------------------------------

    @staticmethod
    def cancel_booking(db: DbSession, reservation_id: uuid.UUID, user_id: uuid.UUID) -> dict:
        with atomic_transaction(db):
            reservation = ReservationRepository.get_reservation_for_update(db, reservation_id)
            if not reservation or reservation.user_id != user_id:
                raise NotFoundException("Reservation not found.")
            status = reservation.status.value
            if status == ReservationStatuses.CONFIRMED.value:
                released = CancellationService._release_hold(db, reservation)
                outcome = {"status": "canceled", "refunded_amount": "0.00"}
                delivery_ids: list[uuid.UUID] = []
                audit.record(db, "booking.cancelled", actor_id=user_id,
                             target_type="reservation", target_id=reservation.id)
            elif status == ReservationStatuses.COMPLETED.value:
                if reservation.checked_in_at:
                    raise BadRequestException("This ticket has already been used.")
                if reservation.transferred_from_id:
                    raise BadRequestException(
                        "Transferred tickets can't be refunded; the refund would go to the "
                        "original buyer. You can transfer it on instead.")
                if not reservation.event.canceled_at and _now() >= refund_deadline(reservation.event):
                    raise BadRequestException(
                        f"Bookings can be cancelled up to {settings.CANCELLATION_CUTOFF_HOURS} "
                        "hours before the event.")
                amount, delivery_ids = CancellationService._refund(db, reservation)
                released = CancellationService._return_seats(db, reservation)
                outcome = {"status": "refunded", "refunded_amount": str(amount)}
                audit.record(db, "booking.refunded", actor_id=user_id, target_type="reservation",
                             target_id=reservation.id,
                             details={"amount": str(amount), "reason": "cancelled_by_buyer"})
            else:
                raise IdempotencyConflictException("This booking is already cancelled.")
        CancellationService._after_commit(reservation.event_id, [released])
        enqueue_webhooks(delivery_ids)
        return outcome

    # --- organizer ---------------------------------------------------------

    @staticmethod
    def cancel_event(db: DbSession, event: Event, reason: str | None) -> None:
        """Marks the event cancelled; the bookings are refunded by
        refund_canceled_event (a Celery task, with a beat safety net)."""
        if event.canceled_at:
            raise IdempotencyConflictException("This event is already cancelled.")
        if event.end_time <= _now():
            raise BadRequestException("This event has already happened.")
        event.canceled_at = _now()
        event.cancel_reason = reason
        audit.record(db, "event.cancelled", actor_id=event.organizer_id, target_type="event",
                     target_id=event.id, details={"reason": reason})
        db.commit()
        cache.invalidate(EVENT_LIST, event_namespace(event.id))

    @staticmethod
    def refund_canceled_event(db: DbSession, event_id: uuid.UUID, batch: int = 50) -> int:
        """Refunds or releases every open booking of a cancelled event, one
        booking per transaction, so a failure part-way loses nothing and a
        rerun simply continues. Returns how many bookings it handled."""
        confirmed = _status(db, RESERVATION_STATUS_TYPE, ReservationStatuses.CONFIRMED.value)
        completed = _status(db, RESERVATION_STATUS_TYPE, ReservationStatuses.COMPLETED.value)
        handled = 0
        while True:
            ids = db.scalars(
                select(Reservation.id)
                .where(Reservation.event_id == event_id,
                       Reservation.status_id.in_([confirmed.id, completed.id]))
                .limit(batch)).all()
            if not ids:
                return handled
            for reservation_id in ids:
                delivery_ids: list[uuid.UUID] = []
                with atomic_transaction(db):
                    reservation = ReservationRepository.get_reservation_for_update(db, reservation_id)
                    if reservation.status_id == completed.id:
                        amount, delivery_ids = CancellationService._refund(db, reservation)
                        released = CancellationService._return_seats(db, reservation)
                        audit.record(db, "booking.refunded", target_type="reservation",
                                     target_id=reservation.id,
                                     details={"amount": str(amount), "reason": "event_cancelled"})
                    elif reservation.status_id == confirmed.id:
                        released = CancellationService._release_hold(db, reservation)
                    else:
                        continue  # handled concurrently
                CancellationService._after_commit(event_id, [released])
                enqueue_webhooks(delivery_ids)
                handled += 1

    # --- internals (caller holds the reservation row lock) --------------------

    @staticmethod
    def _release_hold(db: DbSession, reservation: Reservation) -> tuple[uuid.UUID, int]:
        reservation.status = _status(db, RESERVATION_STATUS_TYPE, ReservationStatuses.CANCELED.value)
        return CancellationService._return_seats(db, reservation)

    @staticmethod
    def _return_seats(db: DbSession, reservation: Reservation) -> tuple[uuid.UUID, int]:
        TicketRepository.delete_by_reservation_id(db, reservation.id)
        PromoService.release(db, reservation.promo_code_id)
        TicketTypeRepository.release_tickets(db, reservation.ticket_type_id, reservation.ticket_quantity)
        return reservation.ticket_type_id, reservation.ticket_quantity

    @staticmethod
    def _refund(db: DbSession, reservation: Reservation) -> tuple[Decimal, list[uuid.UUID]]:
        completed = _status(db, TRANSACTION_PAYMENT_STATUS_TYPE, TransactionPaymentStatuses.COMPLETED.value)
        transaction = db.scalar(
            select(Transaction).where(Transaction.reservation_id == reservation.id,
                                      Transaction.payment_status_id == completed.id)
            .with_for_update())
        if not transaction:
            raise InternalInvariantError(f"Paid reservation {reservation.id} has no transaction.")

        # Money first: if the gateway refuses, nothing below is recorded.
        if transaction.payment_method == "razorpay":
            order = db.scalar(select(PaymentOrder).where(PaymentOrder.transaction_id == transaction.id))
            refund = RazorpayClient.refund_payment(order.provider_payment_id)
            transaction.provider_refund_id = refund.get("id")

        CancellationService._post_refund(db, transaction, reservation)
        transaction.payment_status = _status(
            db, TRANSACTION_PAYMENT_STATUS_TYPE, TransactionPaymentStatuses.REFUNDED.value)
        transaction.refunded_at = _now()
        reservation.status = _status(db, RESERVATION_STATUS_TYPE, ReservationStatuses.REFUNDED.value)
        PAYMENTS.labels(provider=transaction.payment_method, outcome="refunded").inc()
        delivery_ids = WebhookService.record_booking(db, transaction, event_type="booking.refunded")
        logger.info("Refunded %s for reservation %s", transaction.amount, reservation.id)
        return transaction.amount, delivery_ids

    @staticmethod
    def _post_refund(db: DbSession, transaction: Transaction, reservation: Reservation) -> None:
        amount = transaction.amount
        accounts = LedgerAccountRepository.get_or_create
        customer = accounts(db, owner_type="customer", owner_id=transaction.user_id)
        clearing = accounts(db, owner_type="platform", name=clearing_account_name(transaction.id))
        organizer = accounts(db, owner_type="organizer", owner_id=reservation.event.organizer_id)
        revenue = accounts(db, owner_type="platform", name=PLATFORM_REVENUE_ACCOUNT)
        # Same accounts, same id order as payouts: a refund and a payout for
        # the same event serialize instead of interleaving.
        LedgerAccountRepository.lock(db, customer, clearing, organizer, revenue)

        settled = LedgerEntryRepository.exists_for_transaction_and_account(db, transaction.id, organizer.id)
        if not settled:
            LedgerService._write_paired_entries(db, transaction.id, clearing, customer, amount)
            return
        fee = (amount * PLATFORM_FEE_RATE).quantize(Decimal("0.01"))
        source: list[tuple[LedgerAccount, Decimal]] = [(organizer, amount - fee), (revenue, fee)]
        for account, part in source:
            LedgerService._write_paired_entries(db, transaction.id, account, customer, part)

    @staticmethod
    def _after_commit(event_id: uuid.UUID, released: list[tuple[uuid.UUID, int]]) -> None:
        """Redis only after the DB commit, so it never runs ahead of it."""
        from src.waitlist.tasks import enqueue_released
        enqueue_released(released)
        for ticket_type_id, quantity in released:
            try:
                if StockService.read(ticket_type_id) is not None:
                    StockService.increment(ticket_type_id, quantity)
            except RedisError:
                REDIS_DEGRADED.labels(component="stock").inc()  # reconciliation fixes it
        cache.invalidate(event_namespace(event_id))
        live.publish(event_id)
