"""Time-based one-time passwords (RFC 6238), as used by authenticator apps.

code = HOTP(secret, floor(unix_time / 30)), where HOTP (RFC 4226) is
HMAC-SHA1(secret, counter), dynamically truncated to 31 bits, mod 10^6.
"""
import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote, urlencode

from cryptography.fernet import Fernet, InvalidToken

from src.core.config import settings

STEP_SECONDS, DIGITS = 30, 6


def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode()  # 160 bits, as RFC 4226 recommends


def hotp(secret_b32: str, counter: int) -> str:
    key = base64.b32decode(secret_b32)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(value % 10 ** DIGITS).zfill(DIGITS)


def current_step(now: float | None = None) -> int:
    return int((time.time() if now is None else now) // STEP_SECONDS)


def matching_step(secret_b32: str, code: str, now: float | None = None) -> int | None:
    """The time step `code` belongs to, allowing one step of clock drift
    either way; None if it doesn't match. Constant-time comparisons."""
    code = code.strip().replace(" ", "")
    if not (code.isdigit() and len(code) == DIGITS):
        return None
    step = current_step(now)
    for candidate in (step - 1, step, step + 1):
        if hmac.compare_digest(hotp(secret_b32, candidate), code):
            return candidate
    return None


def provisioning_uri(secret_b32: str, account: str, issuer: str = "TicketFlow") -> str:
    params = urlencode({"secret": secret_b32, "issuer": issuer, "digits": DIGITS, "period": STEP_SECONDS})
    return f"otpauth://totp/{quote(issuer)}:{quote(account)}?{params}"


# Secrets are encrypted at rest with a key derived from SECRET_KEY, so a
# database dump alone can't generate anyone's codes.
_fernet = Fernet(base64.urlsafe_b64encode(
    hashlib.sha256(settings.SECRET_KEY.encode() + b"|totp-secrets-v1").digest()))


def encrypt(secret_b32: str) -> str:
    return _fernet.encrypt(secret_b32.encode()).decode()


def decrypt(token: str) -> str | None:
    try:
        return _fernet.decrypt(token.encode()).decode()
    except InvalidToken:
        return None
