"""Browser sessions: short-lived JWT access tokens plus rotating refresh
tokens in an httpOnly cookie.

Why: an access token in localStorage can be read by any script that gets
onto the page (XSS). Here the access token lives only in memory and expires
quickly; the long-lived credential is a cookie JavaScript can't read, sent
only to /api/v1/auth, and only for same-site requests.

Rotation and reuse detection: every refresh returns a new refresh token and
retires the old one. If a retired token is ever presented again, someone has
a copy: the whole family (that device's login) is revoked, so a stolen
refresh token works at most until the real user's next refresh.
"""
import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import Request, Response
from sqlalchemy import func, select, update

from src.account.models import User
from src.auth.models import RefreshToken
from src.core.config import settings
from src.core.db import DbSession
from src.core.exceptions import AuthenticationErrorException, NotFoundException
from src.core.logger import logger
from src.core.metrics import AUTH_EVENTS
from src.audit import service as audit

COOKIE_NAME = "tf_refresh"
COOKIE_PATH = "/api/v1/auth"  # the cookie is never sent to any other endpoint
# Two tabs can refresh at the same instant with the same cookie; the loser
# presents a token that was rotated a moment ago. That is not theft, so
# within this window the loser is told to retry (the browser has the new
# cookie by then) instead of the family being revoked.
REUSE_GRACE_SECONDS = 10


class RetryRefresh(AuthenticationErrorException):
    def __init__(self) -> None:
        super().__init__("Session was refreshed elsewhere; retry.")


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)  # columns are naive UTC


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def new_token() -> str:
    return secrets.token_urlsafe(32)  # 256 bits


def set_cookie(response: Response, raw: str) -> None:
    response.set_cookie(
        COOKIE_NAME, raw,
        max_age=settings.REFRESH_TOKEN_DAYS * 86400,
        path=COOKIE_PATH,
        httponly=True,                                   # not readable by JS
        secure=settings.ENVIRONMENT == "production",     # HTTPS only in prod
        samesite="strict",                               # never sent cross-site
    )


def clear_cookie(response: Response) -> None:
    response.delete_cookie(COOKIE_NAME, path=COOKIE_PATH)


def _client(request: Request) -> tuple[str | None, str | None]:
    agent = (request.headers.get("user-agent") or "")[:300] or None
    return agent, request.client.host if request.client else None


class SessionService:
    @staticmethod
    def start(db: DbSession, user_id: uuid.UUID, request: Request,
              family_id: uuid.UUID | None = None) -> str:
        """Issues a refresh token; a new family unless rotating one. The
        caller commits."""
        raw = new_token()
        agent, ip = _client(request)
        db.add(RefreshToken(
            user_id=user_id, family_id=family_id or uuid.uuid4(),
            token_hash=hash_token(raw),
            expires_at=_now() + timedelta(days=settings.REFRESH_TOKEN_DAYS),
            user_agent=agent, ip_address=ip,
        ))
        return raw

    @staticmethod
    def rotate(db: DbSession, raw: str | None, request: Request) -> tuple[User, str]:
        """Exchanges a refresh token for a new one. Returns (user, new token)."""
        if not raw:
            raise AuthenticationErrorException("Not signed in.")
        # Row lock: two concurrent refreshes with one token can't both win.
        token = db.scalar(select(RefreshToken)
                          .where(RefreshToken.token_hash == hash_token(raw))
                          .with_for_update())
        now = _now()
        if not token or token.revoked_at or token.expires_at <= now:
            db.rollback()
            raise AuthenticationErrorException("Session expired. Please sign in again.")
        if token.replaced_at:
            if (now - token.replaced_at).total_seconds() <= REUSE_GRACE_SECONDS:
                db.rollback()
                raise RetryRefresh()
            SessionService._revoke_family(db, token.family_id)
            audit.record(db, "auth.refresh_token_reuse", actor_id=token.user_id,
                         target_type="session", target_id=token.family_id)
            db.commit()
            AUTH_EVENTS.labels(event="refresh_reuse_detected").inc()
            logger.warning("Refresh token reuse detected; revoked session family %s "
                           "for user %s", token.family_id, token.user_id)
            raise AuthenticationErrorException("Session expired. Please sign in again.")

        user = db.get(User, token.user_id)
        if not user or not user.is_active:
            db.rollback()
            raise AuthenticationErrorException("Session expired. Please sign in again.")
        token.replaced_at = now
        new_raw = SessionService.start(db, user.id, request, family_id=token.family_id)
        db.commit()
        AUTH_EVENTS.labels(event="refresh").inc()
        return user, new_raw

    @staticmethod
    def _revoke_family(db: DbSession, family_id: uuid.UUID) -> None:
        db.execute(update(RefreshToken)
                   .where(RefreshToken.family_id == family_id,
                          RefreshToken.revoked_at.is_(None))
                   .values(revoked_at=_now()))

    @staticmethod
    def end(db: DbSession, raw: str | None) -> uuid.UUID | None:
        """Logs out this device only; returns whose session it was."""
        if not raw:
            return None
        token = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == hash_token(raw)))
        if not token:
            return None
        SessionService._revoke_family(db, token.family_id)
        db.commit()
        return token.user_id

    @staticmethod
    def end_all(db: DbSession, user_id: uuid.UUID) -> None:
        """Every device: refresh tokens revoked here; access tokens die via
        users.token_version, which the caller bumps."""
        db.execute(update(RefreshToken)
                   .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
                   .values(revoked_at=_now()))
        db.commit()

    @staticmethod
    def family_of(db: DbSession, raw: str | None) -> uuid.UUID | None:
        if not raw:
            return None
        return db.scalar(select(RefreshToken.family_id)
                         .where(RefreshToken.token_hash == hash_token(raw)))

    @staticmethod
    def list_active(db: DbSession, user_id: uuid.UUID) -> list[dict]:
        """One entry per signed-in device: its newest live token, plus when
        that login started."""
        now = _now()
        started = (select(RefreshToken.family_id,
                          func.min(RefreshToken.created_at).label("signed_in_at"))
                   .where(RefreshToken.user_id == user_id)
                   .group_by(RefreshToken.family_id).subquery())
        rows = db.execute(
            select(RefreshToken, started.c.signed_in_at)
            .join(started, started.c.family_id == RefreshToken.family_id)
            .where(RefreshToken.user_id == user_id,
                   RefreshToken.replaced_at.is_(None),
                   RefreshToken.revoked_at.is_(None),
                   RefreshToken.expires_at > now)
            .order_by(RefreshToken.created_at.desc())
        ).all()
        return [{"id": t.family_id, "user_agent": t.user_agent, "ip_address": t.ip_address,
                 "signed_in_at": signed_in_at, "last_active_at": t.created_at}
                for t, signed_in_at in rows]

    @staticmethod
    def revoke(db: DbSession, user_id: uuid.UUID, family_id: uuid.UUID) -> None:
        exists = db.scalar(select(RefreshToken.id).where(
            RefreshToken.user_id == user_id, RefreshToken.family_id == family_id).limit(1))
        if not exists:
            raise NotFoundException("Session not found.")
        SessionService._revoke_family(db, family_id)
        db.commit()
