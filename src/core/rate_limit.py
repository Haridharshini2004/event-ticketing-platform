"""Redis rate limiting.

Fixed-window counters, one INCR per request in a Lua script so the
increment and the expiry are atomic (a crash between them can't leave a
counter that never expires). Fixed windows allow up to 2x the limit across a
window boundary; that is fine for abuse protection, and much cheaper than a
sliding log. Counters live in Redis, so limits hold across every API worker
and instance.

If Redis is down the limiter fails open: rejecting every login because the
limiter is unavailable would turn a cache outage into a full outage.
"""
from collections.abc import Callable
from dataclasses import dataclass

from fastapi import Request
from redis.exceptions import RedisError

from src.core.config import settings
from src.core.exceptions import RateLimitedException
from src.core.logger import logger
from src.core.metrics import RATE_LIMITED
from src.core.redis import redis_client

_HIT = redis_client.register_script("""
local count = redis.call('INCR', KEYS[1])
if count == 1 then redis.call('EXPIRE', KEYS[1], ARGV[1]) end
return {count, redis.call('TTL', KEYS[1])}
""")


@dataclass(frozen=True)
class Limit:
    scope: str
    limit: int
    window_seconds: int


# Generous for people, tight for scripts. Booking limits are per user, so a
# whole office behind one NAT IP can still buy tickets at a flash sale.
LOGIN = Limit("login", limit=20, window_seconds=60)            # per IP
SIGNUP = Limit("signup", limit=10, window_seconds=60 * 60)     # per IP
RESERVE = Limit("reserve", limit=30, window_seconds=60)        # per user
PAY = Limit("pay", limit=20, window_seconds=60)                # per user
CHECKIN = Limit("checkin", limit=300, window_seconds=60)       # per organizer


def hit(rule: Limit, identity: str) -> None:
    """Counts one request; raises RateLimitedException over the limit."""
    if not settings.RATE_LIMIT_ENABLED:
        return
    try:
        count, ttl = _HIT(keys=[f"ratelimit:{rule.scope}:{identity}"],
                          args=[rule.window_seconds])
    except RedisError as e:
        logger.warning("Rate limiter unavailable, allowing request: %s", e)
        return
    if count > rule.limit:
        RATE_LIMITED.labels(scope=rule.scope).inc()
        raise RateLimitedException(retry_after=max(int(ttl), 1))


def client_ip(request: Request) -> str:
    # In production uvicorn runs with --proxy-headers behind Caddy, so this
    # is the real client address, not the proxy's.
    return request.client.host if request.client else "unknown"


def per_ip(rule: Limit) -> Callable[[Request], None]:
    """FastAPI dependency limiting a route per client IP."""
    def dependency(request: Request) -> None:
        hit(rule, client_ip(request))
    return dependency


# --- login lockout: counts failures only, per account ---

LOGIN_FAILURES = Limit("login_fail", limit=5, window_seconds=15 * 60)


def check_login_allowed(email: str) -> None:
    """Rejects early once an account has had too many recent failures, so
    distributing guesses across IPs doesn't help an attacker."""
    if not settings.RATE_LIMIT_ENABLED:
        return
    key = f"ratelimit:{LOGIN_FAILURES.scope}:{email.lower()}"
    try:
        failures = int(redis_client.get(key) or 0)
        ttl = redis_client.ttl(key)
    except RedisError:
        return
    if failures >= LOGIN_FAILURES.limit:
        RATE_LIMITED.labels(scope=LOGIN_FAILURES.scope).inc()
        raise RateLimitedException(
            retry_after=max(ttl, 1),
            message="Too many failed logins. Try again later.")


def record_login_failure(email: str) -> None:
    try:
        _HIT(keys=[f"ratelimit:{LOGIN_FAILURES.scope}:{email.lower()}"],
             args=[LOGIN_FAILURES.window_seconds])
    except RedisError:
        pass


def clear_login_failures(email: str) -> None:
    try:
        redis_client.delete(f"ratelimit:{LOGIN_FAILURES.scope}:{email.lower()}")
    except RedisError:
        pass
