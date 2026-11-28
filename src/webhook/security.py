import hashlib
import hmac
import ipaddress
import socket
from urllib.parse import urlsplit

from src.core.config import settings


def sign(secret: str, timestamp: str, body: bytes) -> str:
    """The timestamp is signed too, so receivers can reject old replays."""
    message = timestamp.encode() + b"." + body
    return "sha256=" + hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def check_target_url(url: str) -> None:
    """Rejects URLs that would let an organizer make our server call internal
    services (SSRF), e.g. the cloud metadata endpoint. Checked at registration
    and again before every send, since DNS can change. A DNS answer that
    changes between this check and the connection is not covered; block that
    at the network layer."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("target_url must be an http(s) URL.")
    if settings.WEBHOOK_ALLOW_PRIVATE_TARGETS:
        return
    try:
        infos = socket.getaddrinfo(parts.hostname, parts.port or 443)
    except socket.gaierror:
        raise ValueError("target_url host could not be resolved.") from None
    if any(not ipaddress.ip_address(info[4][0]).is_global for info in infos):
        raise ValueError("target_url must resolve to a public address.")
