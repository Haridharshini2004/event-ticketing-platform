"""Password rules, applied at sign-up, password change and reset.

Follows NIST SP 800-63B rather than composition rules ("one symbol, one
digit"), which push people to `Password1!`: require length, reject known
common and context-specific passwords, and allow anything else, including
spaces and passphrases.
"""
import hashlib

import httpx

from src.core.config import settings
from src.core.exceptions import BadRequestException
from src.core.logger import logger

BREACH_RANGE_URL = "https://api.pwnedpasswords.com/range/"

MIN_LENGTH = 8
# bcrypt ignores everything after 72 bytes, so two different long passwords
# could otherwise both log in. Reject instead of silently truncating.
MAX_BYTES = 72

# The most common leaked passwords (and obvious variants), rejected without a
# network call. PASSWORD_BREACH_CHECK_ENABLED adds the full breach corpus.
COMMON = {
    "password", "password1", "password12", "password123", "password1234",
    "passw0rd", "p@ssword", "p@ssw0rd", "12345678", "123456789", "1234567890",
    "11111111", "00000000", "87654321", "12341234", "123123123", "qwerty123",
    "qwertyuiop", "qwerty12", "1q2w3e4r", "1qaz2wsx", "asdfghjkl", "asdf1234",
    "zxcvbnm1", "iloveyou", "iloveyou1", "sunshine", "princess", "football",
    "baseball", "welcome1", "welcome123", "letmein1", "monkey123", "dragon123",
    "abc12345", "abcd1234", "admin123", "administrator", "trustno1", "superman",
    "starwars", "whatever", "computer", "internet", "michael1", "shadow123",
    "master123", "changeme", "changeme123", "default1", "secret123", "test1234",
    "testtest", "india123", "india@123", "bharat123", "cricket1", "chennai123",
    "mumbai123", "bangalore", "ticketing", "tickets123", "concert1", "event123",
}


def validate_password(password: str, *, email: str = "", username: str = "") -> None:
    """Raises BadRequestException with a message a person can act on."""
    if len(password) < MIN_LENGTH:
        raise BadRequestException(f"Password must be at least {MIN_LENGTH} characters.")
    if len(password.encode()) > MAX_BYTES:
        raise BadRequestException("Password is too long (72 bytes maximum).")
    lowered = password.lower()
    if lowered in COMMON or len(set(lowered)) <= 2:
        raise BadRequestException("This password is too common. Try a short phrase instead.")
    for value in (username.lower(), email.lower().split("@")[0]):
        if len(value) >= 3 and value in lowered:
            raise BadRequestException("Password must not contain your username or email.")
    if settings.PASSWORD_BREACH_CHECK_ENABLED and is_breached(password):
        raise BadRequestException(
            "This password has appeared in a data breach. Choose a different one.")


def is_breached(password: str) -> bool:
    """k-anonymity: we send a 5-character hash prefix and match the rest here,
    so neither the password nor its full hash leaves the server. Fails open:
    their outage must not stop sign-ups."""
    digest = hashlib.sha1(password.encode(), usedforsecurity=False).hexdigest().upper()
    prefix, suffix = digest[:5], digest[5:]
    try:
        response = httpx.get(BREACH_RANGE_URL + prefix, timeout=2,
                             headers={"Add-Padding": "true", "User-Agent": "ticketing-api"})
        response.raise_for_status()
    except httpx.HTTPError as e:
        logger.warning(f"Password breach check unavailable: {type(e).__name__}")
        return False
    for line in response.text.splitlines():
        found, _, count = line.partition(":")
        if found == suffix:
            return int(count) > 0  # padding rows have a count of 0
    return False
