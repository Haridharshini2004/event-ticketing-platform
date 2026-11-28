"""Cache-aside with versioned keys.

Invalidation bumps a version number instead of deleting keys: a reader that
loaded old data just before a write can only store it under the old version,
so it can never be served afterwards. Old entries simply expire.
"""
import json
from collections.abc import Callable
from typing import Any

from redis.exceptions import RedisError

from src.core.logger import logger
from src.core.metrics import REDIS_DEGRADED
from src.core.redis import redis_client

DEFAULT_TTL_SECONDS = 300


def get_or_set(
    namespace: str,
    key: str,
    loader: Callable[[], Any],
    ttl: int = DEFAULT_TTL_SECONDS,
) -> Any:
    """`loader` must return JSON-serializable data.

    Fails open: if Redis is down, reads go straight to the database. Slower,
    but the site stays up."""
    try:
        version = redis_client.get(f"cache:version:{namespace}") or "0"
        full_key = f"cache:{namespace}:v{version}:{key}"
        cached = redis_client.get(full_key)
    except RedisError:
        REDIS_DEGRADED.labels(component="cache").inc()
        return loader()
    if cached is not None:
        return json.loads(cached)

    value = loader()
    try:
        redis_client.set(full_key, json.dumps(value), ex=ttl)
    except RedisError:
        REDIS_DEGRADED.labels(component="cache").inc()
    return value


def invalidate(*namespaces: str) -> None:
    """Call only after the DB commit. If Redis is down the write has still
    happened; entries cached before the outage can be served until their
    TTL (DEFAULT_TTL_SECONDS) runs out. Bookings never read from this cache,
    so a stale page can't cause an oversell."""
    for namespace in namespaces:
        try:
            redis_client.incr(f"cache:version:{namespace}")
        except RedisError:
            REDIS_DEGRADED.labels(component="cache").inc()
            logger.error("Cache invalidation failed for %s", namespace)
