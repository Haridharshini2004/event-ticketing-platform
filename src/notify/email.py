"""Plain-text notification emails, sent from Celery tasks.

With EMAILS_ENABLED=false (development, tests) nothing is sent: the message
is logged and kept in `outbox` so tests can assert on it.
"""
import asyncio

from src.core.config import settings
from src.core.logger import logger

outbox: list[dict] = []  # dev/test only


def send(to: str, subject: str, body: str) -> None:
    if not settings.EMAILS_ENABLED:
        outbox.append({"to": to, "subject": subject, "body": body})
        logger.info("Email (not sent, EMAILS_ENABLED=false) to %s: %s", to, subject)
        return
    from fastapi_mail import FastMail, MessageSchema, MessageType

    from src.event.background_tasks import conf
    asyncio.run(FastMail(conf).send_message(MessageSchema(
        subject=subject, recipients=[to], body=body, subtype=MessageType.plain)))


def event_link(event_id) -> str:
    return f"{settings.FRONTEND_URL.rstrip('/')}/events/{event_id}"
