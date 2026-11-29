"""Data retention: delete what we have no reason to keep.

Runs nightly (Celery beat). Each rule deletes in batches of BATCH rows, each
its own short transaction, so a backlog of millions of rows never holds a
long lock or a giant transaction on a live database; between batches other
work proceeds. Financial records (transactions, ledger, refunds) are never
touched: they're kept for the law, as with account deletion.
"""
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, delete, or_, select

from src.audit.models import AuditEvent
from src.auth.models import EmailVerificationToken, PasswordResetToken, RefreshToken
from src.core.config import settings
from src.core.db import SessionLocal
from src.core.metrics import RETENTION_DELETED
from src.event.models.event import Event
from src.waitlist.models import WaitlistEntry
from src.webhook.models import WebhookDelivery

BATCH = 1000


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def rules() -> dict:
    """name -> (model, condition). Evaluated at run time (uses now)."""
    now = _now()
    week = now - timedelta(days=7)
    return {
        # Sessions: gone a week after expiry or revocation (kept briefly for
        # reuse detection and the security activity view).
        "refresh_tokens": (RefreshToken, or_(RefreshToken.expires_at < week,
                                             RefreshToken.revoked_at < week)),
        "password_reset_tokens": (PasswordResetToken, or_(PasswordResetToken.expires_at < week,
                                                          PasswordResetToken.used_at < week)),
        "email_verification_tokens": (EmailVerificationToken, or_(
            EmailVerificationToken.expires_at < week, EmailVerificationToken.used_at < week)),
        "webhook_deliveries": (WebhookDelivery, and_(
            WebhookDelivery.status.in_(["delivered", "failed"]),
            WebhookDelivery.created_at < now - timedelta(days=settings.WEBHOOK_LOG_RETENTION_DAYS))),
        "audit_events": (AuditEvent, AuditEvent.created_at
                         < now - timedelta(days=settings.AUDIT_RETENTION_DAYS)),
        "waitlist_entries": (WaitlistEntry, WaitlistEntry.event_id.in_(
            select(Event.id).where(or_(Event.end_time < now, Event.canceled_at.isnot(None))))),
    }


def purge(batch: int = BATCH) -> dict[str, int]:
    deleted: dict[str, int] = {}
    for name, (model, condition) in rules().items():
        total = 0
        while True:
            with SessionLocal() as db:
                ids = select(model.id).where(condition).limit(batch).scalar_subquery()
                count = db.execute(delete(model).where(model.id.in_(ids))).rowcount
                db.commit()
            total += count
            if count < batch:
                break
        deleted[name] = total
        if total:
            RETENTION_DELETED.labels(table=name).inc(total)
    return deleted
