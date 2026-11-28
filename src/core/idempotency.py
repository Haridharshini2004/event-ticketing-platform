import hashlib
import json
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel
from redis.exceptions import RedisError

from src.core.config import settings
from src.core.exceptions import IdempotencyConflictException
from src.core.logger import logger
from src.core.redis import redis_client


class IdempotencyService:
    """Guards an endpoint against being double-executed when a client
    retries a request (timeout, double-click) with the same
    `Idempotency-Key`: the first call's response is cached and replayed
    verbatim to any retry, instead of re-running the side effect."""

    @staticmethod
    def _key(scope: str, idempotency_key: str) -> str:
        return f"idempotency:{scope}:{idempotency_key}"

    @staticmethod
    def _hash(raw_body: bytes) -> str:
        return hashlib.sha256(raw_body).hexdigest()

    @classmethod
    def execute(
        cls,
        scope: str,
        idempotency_key: str,
        raw_body: bytes,
        func: Callable[..., Any],
        *args: Any,
        **kwargs: Any,
    ) -> tuple[dict, bool]:
        """Returns (response_payload, was_replayed).

        `scope` must identify the caller and the resource, so one user's key
        can never replay another user's (or another endpoint's) response."""
        key = cls._key(scope, idempotency_key)
        request_hash = cls._hash(raw_body)

        claimed = redis_client.set(
            key,
            json.dumps({"status": "in_progress", "request_hash": request_hash}),
            nx=True,
            ex=settings.IDEMPOTENCY_KEY_TTL_SECONDS,
        )

        if not claimed:
            existing = json.loads(redis_client.get(key) or "{}")

            if existing.get("request_hash") != request_hash:
                raise IdempotencyConflictException(
                    "This Idempotency-Key was already used with a "
                    "different request body."
                )

            if existing.get("status") == "completed":
                return existing["response"], True

            raise IdempotencyConflictException(
                "A request with this Idempotency-Key is still being "
                "processed. Retry shortly."
            )

        try:
            result = func(*args, **kwargs)
        except Exception:
            # Nothing durable happened (the DB transaction rolled back) —
            # release the claim so a retry starts fresh rather than being
            # stuck replaying a failure for the rest of the TTL.
            redis_client.delete(key)
            raise

        response_payload = (
            result.model_dump(mode="json")
            if isinstance(result, BaseModel)
            else result
        )

        try:
            redis_client.set(
                key,
                json.dumps({
                    "status": "completed",
                    "request_hash": request_hash,
                    "response": response_payload,
                }),
                ex=settings.IDEMPOTENCY_KEY_TTL_SECONDS,
            )
        except RedisError:
            # The work is committed: report success. A retry with this key
            # then gets 409 "still processing" instead of a replay, and the DB
            # row lock still stops a second payment.
            logger.error("Could not store idempotent response for %s", key)

        return response_payload, False
