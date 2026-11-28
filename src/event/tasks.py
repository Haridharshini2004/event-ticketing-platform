import uuid

from celery import shared_task
from sqlalchemy import select

from src.core.db import SessionLocal
from src.core.logger import logger
from src.event.models.event import TicketType
from src.event.services.reservation import ReservationService
from src.event.services.stock import StockService
from src.event.services.waiting_queue import WaitingQueueService


@shared_task(name="event.reconcile_stock_counters")
def reconcile_stock_counters() -> None:
    """The DB is always the source of truth for remaining_tickets; this
    periodically rewrites the Redis mirror to match it, correcting any
    drift (e.g. a crash between a Redis decrement and its DB write, or a
    Redis restart/flush) regardless of which STOCK_STRATEGY is active."""
    with SessionLocal() as db:
        ticket_types = db.scalars(select(TicketType)).all()
        corrected = 0
        for t_type in ticket_types:
            current = StockService.read(t_type.id)
            if current != t_type.remaining_tickets:
                StockService.seed(t_type.id, t_type.remaining_tickets)
                corrected += 1

        if corrected:
            logger.warning(
                f"Reconciled {corrected} stock counter(s) against the DB."
            )


@shared_task(name="event.release_expired_reservations")
def release_expired_reservations() -> None:
    with SessionLocal() as db:
        released = ReservationService.release_expired_reservations(db)
    if released:
        logger.info(f"Released {released} expired reservation(s).")


@shared_task(name="event.refund_canceled_event")
def refund_canceled_event(event_id: str) -> None:
    from src.event.services.cancellation import CancellationService
    with SessionLocal() as db:
        handled = CancellationService.refund_canceled_event(db, uuid.UUID(event_id))
    logger.info(f"Cancelled event {event_id}: closed {handled} booking(s).")


@shared_task(name="event.finish_event_cancellations")
def finish_event_cancellations() -> None:
    """Safety net: picks up cancelled events whose refund task was lost or
    crashed part-way. Refunding is idempotent per booking."""
    from sqlalchemy import select

    from src.core.models import DataLookup
    from src.event.models.event import Event
    from src.event.models.reservation import Reservation
    with SessionLocal() as db:
        open_statuses = select(DataLookup.id).where(DataLookup.value.in_(
            ["reservation_status_confirmed", "reservation_status_completed"]))
        event_ids = db.scalars(
            select(Event.id).where(Event.canceled_at.isnot(None))
            .where(select(Reservation.id).where(
                Reservation.event_id == Event.id,
                Reservation.status_id.in_(open_statuses)).exists())).all()
    for event_id in event_ids:
        refund_canceled_event.delay(str(event_id))


@shared_task(name="event.admit_from_waiting_queues")
def admit_from_waiting_queues() -> None:
    with SessionLocal() as db:
        for event_id in WaitingQueueService.active_event_ids():
            has_stock = db.scalar(
                select(TicketType.id)
                .where(TicketType.event_id == event_id,
                       TicketType.remaining_tickets > 0)
                .limit(1)
            )
            if has_stock:
                admitted = WaitingQueueService.admit_batch(event_id)
                if admitted:
                    logger.info(f"Admitted {admitted} user(s) for event {event_id}.")
