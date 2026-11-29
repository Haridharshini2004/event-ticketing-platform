"""Circuit breaker for calls to services we don't control (Razorpay,
organizers' webhook endpoints).

Without one, a partner that hangs makes every caller wait out its timeout:
threads and connections pile up and our own service degrades. With one,
after `threshold` failures within `window` seconds the circuit opens and
calls fail immediately for `cooldown` seconds; then exactly one trial call
is let through (half-open), and its result closes or reopens the circuit.

State lives in Redis, not in process memory, so every API worker and
server trips together, instead of each one rediscovering the outage the
hard way. If Redis itself is down the breaker stays out of the way (calls
go through): it's a protection, not a dependency.
"""
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeVar

from redis.exceptions import RedisError

from src.core.logger import logger
from src.core.metrics import CIRCUIT_EVENTS
from src.core.redis import redis_client

T = TypeVar("T")


class CircuitOpenError(Exception):
    def __init__(self, name: str, retry_in: float) -> None:
        self.name, self.retry_in = name, retry_in
        super().__init__(f"{name} is unavailable (circuit open); retry in {retry_in:.0f}s")


@dataclass(frozen=True)
class CircuitBreaker:
    name: str
    threshold: int = 5
    window: int = 60
    cooldown: int = 30

    def _key(self, part: str) -> str:
        return f"circuit:{self.name}:{part}"

    def state(self) -> str:
        try:
            open_until = float(redis_client.get(self._key("open_until")) or 0)
        except RedisError:
            return "closed"
        if not open_until:
            return "closed"
        return "open" if time.time() < open_until else "half_open"

    def call(self, fn: Callable[[], T]) -> T:
        try:
            open_until = float(redis_client.get(self._key("open_until")) or 0)
            if open_until:
                if time.time() < open_until:
                    CIRCUIT_EVENTS.labels(circuit=self.name, event="rejected").inc()
                    raise CircuitOpenError(self.name, open_until - time.time())
                # Half-open: one trial call; everyone else keeps failing fast.
                if not redis_client.set(self._key("probe"), 1, nx=True, ex=self.cooldown):
                    CIRCUIT_EVENTS.labels(circuit=self.name, event="rejected").inc()
                    raise CircuitOpenError(self.name, self.cooldown)
        except RedisError:
            return fn()

        try:
            result = fn()
        except Exception:
            self._record_failure()
            raise
        self._record_success(was_open=bool(open_until))
        return result

    def _record_failure(self) -> None:
        try:
            failures = redis_client.incr(self._key("failures"))
            if failures == 1:
                redis_client.expire(self._key("failures"), self.window)
            probing = redis_client.delete(self._key("probe"))
            if failures >= self.threshold or probing:
                redis_client.set(self._key("open_until"), time.time() + self.cooldown)
                CIRCUIT_EVENTS.labels(circuit=self.name, event="opened").inc()
                logger.error("Circuit %s opened after %s failures", self.name, failures)
        except RedisError:
            pass

    def _record_success(self, was_open: bool) -> None:
        try:
            redis_client.delete(self._key("failures"), self._key("open_until"), self._key("probe"))
        except RedisError:
            return
        if was_open:
            CIRCUIT_EVENTS.labels(circuit=self.name, event="closed").inc()
            logger.info("Circuit %s closed: %s is answering again", self.name, self.name)
