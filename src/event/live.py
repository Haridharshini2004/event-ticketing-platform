"""Live ticket counts over WebSockets.

After any commit that changes stock (booking, release, cancellation), the
API publishes the event's current counts to a Redis pub/sub channel. Every
API worker subscribes for the browsers connected to it, so an update from
the worker that took the booking reaches viewers on all workers and servers.
Delivery is best effort: if Redis is down, pages just stop updating live
(the counts are still correct on reload, and bookings are unaffected).
"""
import json
import threading
import uuid

import redis.asyncio as aioredis
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from redis.exceptions import RedisError
from sqlalchemy import select

from src.core.config import settings
from src.core.db import SessionLocal
from src.core.logger import logger
from src.core.metrics import REDIS_DEGRADED
from src.core.redis import redis_client
from src.event.models.event import Seat, Ticket, TicketType

router = APIRouter(tags=["Event"])


def channel(event_id) -> str:
    return f"live:event:{event_id}"


# During a flash sale an event can take hundreds of bookings a second;
# publishing each one would cost a database session per booking (measured:
# ~25% lower throughput). Instead the first change in a window claims a
# short Redis key and schedules one publish at the end of the window, which
# reads the latest counts and so covers every booking in it. Changes after
# the window claim a new one, so the final state is always published.
COALESCE_MS = 200


def publish(event_id: uuid.UUID) -> None:
    """Call after the commit that changed stock."""
    if not settings.LIVE_UPDATES_ENABLED:
        return
    try:
        claimed = redis_client.set(f"live:pending:{event_id}", 1, nx=True, px=COALESCE_MS)
    except RedisError:
        REDIS_DEGRADED.labels(component="live").inc()
        return
    if claimed:
        timer = threading.Timer(COALESCE_MS / 1000, _publish_now, args=(event_id,))
        timer.daemon = True
        timer.start()


def _publish_now(event_id: uuid.UUID) -> None:
    try:
        with SessionLocal() as db:
            counts = {str(tt_id): remaining for tt_id, remaining in db.execute(
                select(TicketType.id, TicketType.remaining_tickets)
                .where(TicketType.event_id == event_id))}
            seated = db.scalar(select(Seat.id).where(Seat.event_id == event_id).limit(1)) is not None
            taken = [str(s) for s in db.scalars(
                select(Ticket.seat_id).join(Seat, Seat.id == Ticket.seat_id)
                .where(Seat.event_id == event_id))] if seated else None
        redis_client.publish(channel(event_id), json.dumps(
            {"type": "stock", "remaining": counts, "taken_seats": taken}))
    except RedisError:
        REDIS_DEGRADED.labels(component="live").inc()
    except Exception:  # never let a live update break a booking
        logger.exception("Live update failed for event %s", event_id)


@router.websocket("/events/{event_id}/live")
async def live_updates(websocket: WebSocket, event_id: uuid.UUID) -> None:
    """Pushes {"type": "stock", "remaining": {ticket_type_id: n}, "taken_seats": [...]}
    whenever availability changes. Public data, so no sign-in needed."""
    await websocket.accept()
    client = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
    pubsub = client.pubsub()
    try:
        await pubsub.subscribe(channel(event_id))
        await websocket.send_json({"type": "ready"})
        while True:
            message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=25)
            if message:
                await websocket.send_text(message["data"])
            else:
                await websocket.send_json({"type": "ping"})  # keeps proxies from closing idle sockets
    except (WebSocketDisconnect, RuntimeError):
        pass
    except RedisError:
        REDIS_DEGRADED.labels(component="live").inc()
        await websocket.close(code=1011)
    finally:
        await pubsub.aclose()
        await client.aclose()
