"""Email verification.

A new account gets a single-use link (256-bit token, stored hashed, valid
24 h; requesting another voids the old one). Signing in works without it,
but booking and creating events need a verified address, so accounts made
with someone else's email can't transact.
"""
import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

from sqlalchemy import select, update

from src.account.models import User
from src.audit import service as audit
from src.auth.models import EmailVerificationToken
from src.auth.sessions import hash_token, new_token
from src.core.config import settings
from src.core.db import DbSession
from src.core.exceptions import BadRequestException, ForbiddenException
from src.notify import email

VALID_FOR = timedelta(hours=24)


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def require_verified(user) -> None:
    """Call before booking or creating events."""
    if not getattr(user, "email_verified", True):
        raise ForbiddenException("Verify your email address first. Check your inbox for the link.")


class EmailVerificationService:
    @staticmethod
    def issue(db: DbSession, user: User) -> str:
        """Creates a token and returns the link (caller sends it)."""
        db.execute(update(EmailVerificationToken)
                   .where(EmailVerificationToken.user_id == user.id, EmailVerificationToken.used_at.is_(None))
                   .values(used_at=_now()))
        raw = new_token()
        db.add(EmailVerificationToken(user_id=user.id, token_hash=hash_token(raw),
                                      expires_at=_now() + VALID_FOR))
        db.commit()
        return f"{settings.FRONTEND_URL.rstrip('/')}/verify-email?{urlencode({'token': raw})}"

    @staticmethod
    def send(db: DbSession, user_id: uuid.UUID) -> bool:
        user = db.get(User, user_id)
        if not user or user.email_verified_at:
            return False
        link = EmailVerificationService.issue(db, user)
        email.send(user.email, "Confirm your TicketFlow email",
                   f"Welcome to TicketFlow! Confirm your email to start booking:\n{link}\n\n"
                   "The link works once and expires in 24 hours. "
                   "If you didn't sign up, ignore this email.")
        return True

    @staticmethod
    def confirm(db: DbSession, raw: str) -> None:
        token = db.scalar(select(EmailVerificationToken)
                          .where(EmailVerificationToken.token_hash == hash_token(raw))
                          .with_for_update())
        if not token or token.used_at or token.expires_at <= _now():
            raise BadRequestException("This link is invalid or has expired. Request a new one.")
        token.used_at = _now()
        user = db.get(User, token.user_id)
        user.email_verified_at = user.email_verified_at or _now()
        audit.record(db, "account.email_verified", actor_id=user.id)
        db.commit()
