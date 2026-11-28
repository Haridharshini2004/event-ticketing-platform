"""Virtual waiting room for high-demand events: users queue in a Redis sorted
set and a beat task admits them in batches, so only a bounded number reach the
booking path (and the database) at a time."""
import time
import uuid
from contextlib import contextmanager

from src.core.config import settings
from src.core.exceptions import ForbiddenException
from src.core.redis import redis_client

ACTIVE_QUEUES = "queue:active"

# Pop and admit in one step, so a crash can't drop someone between the two.
_ADMIT_SCRIPT = redis_client.register_script("""
local popped = redis.call('ZPOPMIN', KEYS[1], ARGV[1])
for i = 1, #popped, 2 do
    redis.call('SET', ARGV[2] .. popped[i], '1', 'EX', ARGV[3])
end
return #popped / 2
""")


class WaitingQueueService:
    @staticmethod
    def _queue_key(event_id: uuid.UUID) -> str:
        return f"queue:{event_id}"

    @staticmethod
    def _admission_prefix(event_id: uuid.UUID) -> str:
        return f"admitted:{event_id}:"

    @classmethod
    def join(cls, event_id: uuid.UUID, user_id: uuid.UUID) -> dict:
        if not redis_client.exists(cls._admission_prefix(event_id) + str(user_id)):
            # NX: rejoining keeps the original place in line.
            redis_client.zadd(
                cls._queue_key(event_id), {str(user_id): time.time()}, nx=True)
            redis_client.sadd(ACTIVE_QUEUES, str(event_id))
        return cls.status(event_id, user_id)

    @classmethod
    def status(cls, event_id: uuid.UUID, user_id: uuid.UUID) -> dict:
        ttl = redis_client.ttl(cls._admission_prefix(event_id) + str(user_id))
        if ttl > 0:
            return {"status": "admitted", "position": None, "expires_in": ttl}
        rank = redis_client.zrank(cls._queue_key(event_id), str(user_id))
        if rank is None:
            return {"status": "not_queued", "position": None, "expires_in": None}
        return {"status": "waiting", "position": rank + 1, "expires_in": None}

    @classmethod
    def active_event_ids(cls) -> list[str]:
        return list(redis_client.smembers(ACTIVE_QUEUES))

    @classmethod
    def admit_batch(cls, event_id: uuid.UUID) -> int:
        return int(_ADMIT_SCRIPT(
            keys=[cls._queue_key(event_id)],
            args=[
                settings.WAITING_QUEUE_ADMIT_BATCH_SIZE,
                cls._admission_prefix(event_id),
                settings.WAITING_QUEUE_ADMISSION_TTL_SECONDS,
            ],
        ))

    @classmethod
    @contextmanager
    def consume_admission(cls, event_id: uuid.UUID, user_id: uuid.UUID):
        """One admission buys one reservation. Claimed up front so parallel
        requests can't share it; handed back if the reservation fails."""
        key = cls._admission_prefix(event_id) + str(user_id)
        ttl = redis_client.ttl(key)
        if not redis_client.delete(key):
            raise ForbiddenException(
                "This event has a waiting queue. Join it and wait to be admitted.")
        try:
            yield
        except Exception:
            redis_client.set(key, "1", ex=max(ttl, 1))
            raise
