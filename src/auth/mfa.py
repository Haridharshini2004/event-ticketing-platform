"""Two-factor sign-in with an authenticator app.

Setup: a fresh secret is stored encrypted (not yet active) and shown as a
QR code. Enable: the user proves their app works by entering a code; then
10 recovery codes are shown once and stored hashed.

Sign-in: a correct password for a 2FA account returns a 5-minute challenge
token instead of a session. POST /auth/login/2fa exchanges it plus a valid
code (or an unused recovery code) for the session. A code is accepted at
most once (the last used time step is stored), attempts are rate limited per
account, and the challenge token carries the token_version, so signing out
everywhere also kills pending challenges.
"""
import base64
import io
import secrets
import uuid
from datetime import UTC, datetime, timedelta

import jwt
import qrcode
from sqlalchemy import delete, select

from src.account.models import User
from src.audit import service as audit
from src.auth import totp
from src.auth.models import MfaRecoveryCode
from src.auth.sessions import hash_token
from src.core import rate_limit
from src.core.config import settings
from src.core.db import DbSession
from src.core.exceptions import AuthenticationErrorException, BadRequestException

CHALLENGE_MINUTES = 5
MFA_ATTEMPTS = rate_limit.Limit("mfa", limit=5, window_seconds=5 * 60)


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class MfaService:
    @staticmethod
    def start_setup(db: DbSession, user: User) -> dict:
        if user.totp_enabled_at:
            raise BadRequestException("Two-factor sign-in is already on.")
        secret = totp.new_secret()
        user.totp_secret_enc = totp.encrypt(secret)
        db.commit()
        uri = totp.provisioning_uri(secret, user.email)
        png = io.BytesIO()
        qrcode.make(uri).save(png, format="PNG")
        return {"secret": secret, "otpauth_uri": uri,
                "qr_png_base64": base64.b64encode(png.getvalue()).decode()}

    @staticmethod
    def enable(db: DbSession, user: User, code: str) -> list[str]:
        if user.totp_enabled_at:
            raise BadRequestException("Two-factor sign-in is already on.")
        if not user.totp_secret_enc:
            raise BadRequestException("Start setup first.")
        MfaService._check_code(db, user, code, allow_recovery=False)
        user.totp_enabled_at = _now()
        codes = MfaService._new_recovery_codes(db, user.id)
        audit.record(db, "auth.2fa_enabled", actor_id=user.id)
        db.commit()
        return codes

    @staticmethod
    def disable(db: DbSession, user: User, code: str) -> None:
        if not user.totp_enabled_at:
            raise BadRequestException("Two-factor sign-in is off.")
        MfaService._check_code(db, user, code, allow_recovery=True)
        user.totp_enabled_at = user.totp_secret_enc = user.totp_last_step = None
        db.execute(delete(MfaRecoveryCode).where(MfaRecoveryCode.user_id == user.id))
        audit.record(db, "auth.2fa_disabled", actor_id=user.id)
        db.commit()

    # --- sign-in challenge ----------------------------------------------------

    @staticmethod
    def challenge_token(user) -> str:
        return jwt.encode({"sub": str(user.id), "typ": "mfa", "ver": user.token_version,
                           "exp": datetime.now(UTC) + timedelta(minutes=CHALLENGE_MINUTES)},
                          settings.SECRET_KEY, algorithm=settings.ALGORITHM)

    @staticmethod
    def complete_challenge(db: DbSession, challenge: str, code: str) -> User:
        try:
            claims = jwt.decode(challenge, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
            if claims.get("typ") != "mfa":  # an access token must not pass as a challenge
                raise jwt.InvalidTokenError
            user = db.get(User, uuid.UUID(claims["sub"]))
        except (jwt.InvalidTokenError, KeyError, ValueError):
            raise AuthenticationErrorException("Sign-in expired. Enter your password again.") from None
        if not user or not user.is_active or claims.get("ver") != user.token_version:
            raise AuthenticationErrorException("Sign-in expired. Enter your password again.")
        rate_limit.hit(MFA_ATTEMPTS, str(user.id))
        MfaService._check_code(db, user, code, allow_recovery=True)
        db.commit()
        return user

    # --- internals ------------------------------------------------------------

    @staticmethod
    def _check_code(db: DbSession, user: User, code: str, allow_recovery: bool) -> None:
        """Accepts a fresh TOTP code, or (if allowed) an unused recovery code.
        Caller commits."""
        secret = totp.decrypt(user.totp_secret_enc or "")
        step = totp.matching_step(secret, code) if secret else None
        if step is not None:
            if user.totp_last_step is not None and step <= user.totp_last_step:
                raise BadRequestException("That code was already used. Wait for the next one.")
            user.totp_last_step = step
            return
        if allow_recovery:
            normalized = code.strip().replace("-", "").replace(" ", "").lower()
            recovery = db.scalar(select(MfaRecoveryCode).where(
                MfaRecoveryCode.user_id == user.id, MfaRecoveryCode.used_at.is_(None),
                MfaRecoveryCode.code_hash == hash_token(normalized)).with_for_update())
            if recovery:
                recovery.used_at = _now()
                audit.record(db, "auth.recovery_code_used", actor_id=user.id)
                return
        audit.record(db, "auth.2fa_failed", actor_id=user.id, commit=True)
        raise BadRequestException("That code isn't right. Check your authenticator app.")

    @staticmethod
    def _new_recovery_codes(db: DbSession, user_id: uuid.UUID) -> list[str]:
        db.execute(delete(MfaRecoveryCode).where(MfaRecoveryCode.user_id == user_id))
        codes = [secrets.token_hex(5) for _ in range(10)]  # 40 bits each, single use
        db.add_all(MfaRecoveryCode(user_id=user_id, code_hash=hash_token(c)) for c in codes)
        return [f"{c[:5]}-{c[5:]}" for c in codes]
