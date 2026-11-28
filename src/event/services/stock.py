import uuid
from enum import Enum

from redis.exceptions import RedisError

from src.core.logger import logger
from src.core.metrics import REDIS_DEGRADED
from src.core.redis import redis_client

# Atomically checks-and-decrements a per-ticket-type counter in one round
# trip, so two concurrent requests can never both see "enough stock left"
# for the same last few tickets (the race the DB row lock also guards
# against, just without a DB round trip).
_TRY_DECREMENT_SCRIPT = """
local current = redis.call('GET', KEYS[1])
if current == false then
    return -1
end
current = tonumber(current)
local qty = tonumber(ARGV[1])
if current >= qty then
    redis.call('DECRBY', KEYS[1], qty)
    return current - qty
end
return -2
"""


class StockDecrementResult(Enum):
    SUCCESS = "success"
    INSUFFICIENT_STOCK = "insufficient_stock"
    # Redis has no entry for this ticket type yet (first touch after the
    # strategy was switched on, or a cache flush) — the DB row is still the
    # source of truth, so the caller re-seeds from it and retries once.
    NOT_SEEDED = "not_seeded"


class StockService:
    _try_decrement_script = redis_client.register_script(_TRY_DECREMENT_SCRIPT)

    @staticmethod
    def _key(ticket_type_id: uuid.UUID) -> str:
        return f"stock:ticket_type:{ticket_type_id}"

    @classmethod
    def seed(cls, ticket_type_id: uuid.UUID, remaining_tickets: int) -> None:
        redis_client.set(cls._key(ticket_type_id), remaining_tickets)

    @classmethod
    def sync_after_commit(cls, ticket_type_id: uuid.UUID, remaining_tickets: int) -> None:
        """Mirrors a committed DB value into Redis. A failure here is logged,
        not raised: the DB write already happened, the DB constraint still
        prevents overselling, and the reconciliation task re-syncs Redis."""
        try:
            cls.seed(ticket_type_id, remaining_tickets)
        except RedisError:
            REDIS_DEGRADED.labels(component="stock").inc()
            logger.error("Stock sync to Redis failed for %s", ticket_type_id)

    @classmethod
    def seed_if_missing(cls, ticket_type_id: uuid.UUID, remaining_tickets: int) -> None:
        # NX so a concurrent lazy seed can't overwrite another's decrement.
        redis_client.set(cls._key(ticket_type_id), remaining_tickets, nx=True)

    @classmethod
    def try_decrement(
        cls, ticket_type_id: uuid.UUID, quantity: int
    ) -> StockDecrementResult:
        result = cls._try_decrement_script(
            keys=[cls._key(ticket_type_id)], args=[quantity]
        )
        if result == -1:
            return StockDecrementResult.NOT_SEEDED
        if result == -2:
            return StockDecrementResult.INSUFFICIENT_STOCK
        return StockDecrementResult.SUCCESS

    @classmethod
    def increment(cls, ticket_type_id: uuid.UUID, quantity: int) -> None:
        """Compensates a decrement whose DB write ended up failing/rolling
        back, so Redis doesn't end up permanently lower than the DB."""
        redis_client.incrby(cls._key(ticket_type_id), quantity)

    @classmethod
    def read(cls, ticket_type_id: uuid.UUID) -> int | None:
        value = redis_client.get(cls._key(ticket_type_id))
        return int(value) if value is not None else None
