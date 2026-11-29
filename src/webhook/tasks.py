import json
import time
import uuid
from datetime import timedelta
from urllib.parse import urlsplit

import httpx
from celery import shared_task
from sqlalchemy import select

import src.account.models  # noqa: F401 — registers FK target tables
import src.event.models.reservation  # noqa: F401
from src.core.circuit_breaker import CircuitBreaker, CircuitOpenError
from src.core.db import SessionLocal
from src.core.logger import logger
from src.webhook.models import Webhook, WebhookDelivery
from src.webhook.security import check_target_url, sign
from src.webhook.services import utcnow

MAX_ATTEMPTS = 6
BASE_DELAY_SECONDS = 10


def enqueue(delivery_ids: list[uuid.UUID]) -> None:
    """Best effort: a broker outage must not fail a paid booking. The rows
    stay pending and the sweeper retries them."""
    for delivery_id in delivery_ids:
        try:
            deliver_webhook.apply_async(args=[str(delivery_id)], retry=False)
        except Exception:
            logger.exception(f"Could not enqueue webhook delivery {delivery_id}.")


@shared_task(name="webhook.deliver")
def deliver_webhook(delivery_id: str) -> None:
    retry_in = None
    with SessionLocal() as db:
        # Row lock + status check: the sweeper and a scheduled retry can't
        # both send the same delivery at once.
        delivery = db.scalar(
            select(WebhookDelivery)
            .where(WebhookDelivery.id == uuid.UUID(delivery_id),
                   WebhookDelivery.status == "pending")
            .with_for_update(skip_locked=True))
        if not delivery:
            return
        webhook = db.get(Webhook, delivery.webhook_id)
        if not webhook.is_active:
            delivery.status = "failed"
            delivery.last_error = "Webhook was deactivated."
            db.commit()
            return

        body = json.dumps(
            {"type": delivery.event_type, "data": delivery.payload},
            separators=(",", ":")).encode()
        timestamp = str(int(time.time()))
        circuit = webhook_circuit(webhook.target_url)

        def send() -> None:
            check_target_url(webhook.target_url)
            response = httpx.post(
                webhook.target_url, content=body, timeout=10,
                follow_redirects=False,
                headers={
                    "Content-Type": "application/json",
                    "X-Delivery-ID": str(delivery.id),
                    "X-Timestamp": timestamp,
                    "X-Signature": sign(webhook.secret, timestamp, body),
                })
            if not response.is_success:
                raise ValueError(f"HTTP {response.status_code}")

        try:
            circuit.call(send)
        except CircuitOpenError as e:
            # The receiver is known to be down: don't spend an attempt (or a
            # worker's 10 s timeout) on it; try again once the circuit cools.
            retry_in = max(int(e.retry_in), 1)
            delivery.next_retry_at = utcnow() + timedelta(seconds=retry_in)
            delivery.last_error = "Receiver unavailable (circuit open)"
            db.commit()
            deliver_webhook.apply_async(args=[delivery_id], countdown=retry_in)
            return
        except (httpx.HTTPError, ValueError) as e:
            delivery.attempt_count += 1
            delivery.last_error = str(e)[:500]
            if delivery.attempt_count >= MAX_ATTEMPTS:
                delivery.status, delivery.next_retry_at = "failed", None
            else:
                retry_in = BASE_DELAY_SECONDS * 2 ** (delivery.attempt_count - 1)
                delivery.next_retry_at = utcnow() + timedelta(seconds=retry_in)
            logger.warning(f"Webhook delivery {delivery_id} failed: {e}")
        else:
            delivery.attempt_count += 1
            delivery.status, delivery.next_retry_at = "delivered", None
            delivery.last_error = None
            logger.info(f"Webhook delivery {delivery_id} succeeded.")
        db.commit()

    if retry_in:
        deliver_webhook.apply_async(args=[delivery_id], countdown=retry_in)


def webhook_circuit(target_url: str) -> CircuitBreaker:
    """One circuit per receiving host, so one organizer's dead endpoint
    doesn't slow deliveries to anyone else."""
    return CircuitBreaker(f"webhook:{urlsplit(target_url).hostname}", threshold=5, window=300, cooldown=60)


@shared_task(name="webhook.sweep")
def sweep_deliveries() -> None:
    """Re-enqueues overdue deliveries (lost enqueue, worker restart)."""
    with SessionLocal() as db:
        overdue = list(db.scalars(
            select(WebhookDelivery.id).where(
                WebhookDelivery.status == "pending",
                WebhookDelivery.next_retry_at < utcnow() - timedelta(seconds=30),
            ).limit(100)))
    enqueue(overdue)
