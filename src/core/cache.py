"""Cache-aside with versioned keys.

Invalidation bumps a version number instead of deleting keys: a reader that
loaded old data just before a write can only store it under the old version,
so it can never be served afterwards. Old entries simply expire.
"""
import json
from typing import Any, Callable

from src.core.redis import redis_client

DEFAULT_TTL_SECONDS = 300


def get_or_set(
    namespace: str,
    key: str,
    loader: Callable[[], Any],
    ttl: int = DEFAULT_TTL_SECONDS,
) -> Any:
    """`loader` must return JSON-serializable data."""
    version = redis_client.get(f"cache:version:{namespace}") or "0"
    full_key = f"cache:{namespace}:v{version}:{key}"

    cached = redis_client.get(full_key)
    if cached is not None:
        return json.loads(cached)

    value = loader()
    redis_client.set(full_key, json.dumps(value), ex=ttl)
    return value


def invalidate(*namespaces: str) -> None:
    """Call only after the DB commit."""
    for namespace in namespaces:
        redis_client.incr(f"cache:version:{namespace}")
