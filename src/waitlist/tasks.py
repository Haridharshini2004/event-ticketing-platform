import uuid

from celery import shared_task

from src.core.db import SessionLocal
from src.core.logger import logger


@shared_task(name="waitlist.notify_released")
def notify_released(ticket_type_id: str, count: int) -> None:
    from src.waitlist.service import WaitlistService
    with SessionLocal() as db:
        notified = WaitlistService.notify_released(db, uuid.UUID(ticket_type_id), count)
    if notified:
        logger.info(f"Waitlist: notified {notified} for ticket type {ticket_type_id}")


@shared_task(name="event.send_reminders")
def send_reminders() -> None:
    from src.waitlist.service import ReminderService
    with SessionLocal() as db:
        sent = ReminderService.send_due(db)
    if sent:
        logger.info(f"Sent {sent} event reminder email(s)")


def enqueue_released(released: list[tuple[uuid.UUID, int]]) -> None:
    """Call after the commit that freed the seats."""
    for ticket_type_id, quantity in released:
        try:
            notify_released.delay(str(ticket_type_id), quantity)
        except Exception:  # broker down: the waitlist just waits for the next release
            logger.exception("Could not enqueue waitlist notification")
