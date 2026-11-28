"""Forgot-password flow.

- The request endpoint answers the same way whether or not the email exists,
  so it can't be used to discover who has an account.
- Tokens are 256-bit random, stored only as SHA-256 hashes, single-use, and
  expire after PASSWORD_RESET_MINUTES. Requesting a new one voids older ones.
- A successful reset signs the user out everywhere: if an attacker had the
  account, resetting the password evicts them.
"""
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from sqlalchemy import select, update

from src.account.models import User
from src.account.services import UserService
from src.auth.models import PasswordResetToken
from src.auth.password_policy import validate_password
from src.auth.sessions import SessionService, hash_token, new_token
from src.core.config import settings
from src.core.db import DbSession
from src.core.exceptions import BadRequestException
from src.core.logger import logger
from src.core.metrics import AUTH_EVENTS
from src.audit import service as audit


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class PasswordResetService:
    @staticmethod
    def request(db: DbSession, email: str) -> tuple[str, str] | None:
        """Returns (email, reset link) to send, or None if there's no such
        active account. The caller must respond identically either way."""
        user = db.scalar(select(User).where(User.email == email))
        if not user or not user.is_active:
            return None
        db.execute(update(PasswordResetToken)
                   .where(PasswordResetToken.user_id == user.id,
                          PasswordResetToken.used_at.is_(None))
                   .values(used_at=_now()))
        raw = new_token()
        db.add(PasswordResetToken(
            user_id=user.id, token_hash=hash_token(raw),
            expires_at=_now() + timedelta(minutes=settings.PASSWORD_RESET_MINUTES)))
        audit.record(db, "auth.password_reset_requested", actor_id=user.id)
        db.commit()
        AUTH_EVENTS.labels(event="password_reset_requested").inc()
        link = f"{settings.FRONTEND_URL.rstrip('/')}/reset-password?{urlencode({'token': raw})}"
        return user.email, link

    @staticmethod
    def confirm(db: DbSession, raw: str, new_password: str) -> None:
        token = db.scalar(select(PasswordResetToken)
                          .where(PasswordResetToken.token_hash == hash_token(raw))
                          .with_for_update())
        if not token or token.used_at or token.expires_at <= _now():
            raise BadRequestException(
                "This reset link is invalid or has expired. Request a new one.")
        user = db.get(User, token.user_id)
        validate_password(new_password, email=user.email, username=user.username)
        user.password = UserService.get_password_hash(new_password)
        token.used_at = _now()
        audit.record(db, "auth.password_reset", actor_id=user.id)
        db.commit()
        UserService.bump_token_version(db, user.id)   # kills access tokens
        SessionService.end_all(db, user.id)           # and refresh tokens
        AUTH_EVENTS.labels(event="password_reset").inc()


async def send_reset_email(email: str, link: str) -> None:
    if not settings.EMAILS_ENABLED:
        if settings.ENVIRONMENT == "development":
            # Lets you test the flow locally without an SMTP server.
            logger.info("Password reset link for %s (emails disabled, dev only): %s",
                        email, link)
        else:
            logger.warning("Password reset requested but EMAILS_ENABLED is false")
        return
    from fastapi_mail import FastMail, MessageSchema, MessageType
    from src.event.background_tasks import conf
    await FastMail(conf).send_message(MessageSchema(
        subject="Reset your TicketFlow password",
        recipients=[email],
        body=(f"Someone asked to reset the password for this account.\n\n"
              f"Reset it here (valid for {settings.PASSWORD_RESET_MINUTES} minutes, "
              f"one use only):\n{link}\n\n"
              "If this wasn't you, ignore this email; your password hasn't changed."),
        subtype=MessageType.plain,
    ))
