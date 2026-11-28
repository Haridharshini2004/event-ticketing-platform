from celery import shared_task
from sqlalchemy import select

from src.core.db import SessionLocal
from src.core.logger import logger
from src.event.models.event import TicketType
from src.event.services.reservation import ReservationService
from src.event.services.stock import StockService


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
