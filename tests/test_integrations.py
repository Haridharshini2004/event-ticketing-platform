import json
import uuid
from decimal import Decimal

import httpx
import pytest

from src.core.config import settings
from src.core.db import SessionLocal
from src.core.exceptions import BadRequestException
from src.webhook import tasks
from src.webhook.models import WebhookDelivery
from src.webhook.schemas import WebhookSchema
from src.webhook.security import sign
from src.webhook.services import WebhookService
from tests.test_access import purchase
from tests.test_correctness import reserve


@pytest.mark.parametrize("url", [
    "http://169.254.169.254/latest/meta-data/", "http://127.0.0.1/x",
    "http://10.0.0.5/", "ftp://example.com/",
])
def test_internal_webhook_targets_are_rejected(url, make_sale):
    sale = make_sale(stock=1)
    with SessionLocal() as db, pytest.raises(BadRequestException):
        WebhookService.create(db, WebhookSchema(target_url=url), sale.user.id)


def test_booking_sends_signed_webhook_and_backs_off(make_sale, monkeypatch):
    monkeypatch.setattr(settings, "WEBHOOK_ALLOW_PRIVATE_TARGETS", True)
    scheduled, sent, statuses = [], [], [500, 500, 200]
    monkeypatch.setattr(
        tasks.deliver_webhook, "apply_async",
        lambda args, **kw: scheduled.append((args[0], kw.get("countdown"))))
    monkeypatch.setattr(
        tasks.httpx, "post",
        lambda url, **kw: sent.append(kw) or httpx.Response(statuses.pop(0)))

    sale = make_sale(stock=1)
    with SessionLocal() as db:
        secret = WebhookService.create(
            db, WebhookSchema(target_url="http://receiver.test/hook"),
            sale.user.id).secret
    purchase(sale, reserve(sale))
    delivery_id = scheduled[0][0]

    for _ in range(3):
        tasks.deliver_webhook(delivery_id)

    assert [countdown for _, countdown in scheduled[1:]] == [10, 20]
    request = sent[-1]
    assert request["headers"]["X-Signature"] == sign(
        secret, request["headers"]["X-Timestamp"], request["content"])
    assert json.loads(request["content"])["data"]["amount"] == "10.00"
    with SessionLocal() as db:
        delivery = db.get(WebhookDelivery, uuid.UUID(delivery_id))
        assert (delivery.status, delivery.attempt_count) == ("delivered", 3)


def test_analytics_match_hand_computed_values(make_sale, client, auth):
    sale = make_sale(stock=4)
    for _ in range(3):
        purchase(sale, reserve(sale))
    reserve(sale)  # unpaid: must not count

    url = f"/api/v1/events/{sale.event_id}/analytics"
    data = client.get(url, headers=auth(sale.user.id)).json()

    assert Decimal(data["revenue"]) == Decimal("30.00")
    assert data["attendance"] == 3
    assert data["sell_through_rate"] == 0.75
    assert Decimal(data["daily"][-1]["cumulative_revenue"]) == Decimal("30.00")
    other = make_sale(stock=1)
    assert client.get(url, headers=auth(other.user.id)).status_code == 404


def test_tasks_use_the_configured_app_from_request_threads():
    """FastAPI runs sync endpoints in worker threads; Celery's current app is
    thread-local, so without set_default() .delay() there silently used an
    unconfigured app and failed."""
    import threading

    from src.event.tasks import refund_canceled_event
    from src.webhook.tasks import deliver_webhook
    seen = {}
    thread = threading.Thread(target=lambda: seen.update(
        refund=refund_canceled_event.app.main, webhook=deliver_webhook.app.main))
    thread.start()
    thread.join()
    assert seen == {"refund": "event_ticketing", "webhook": "event_ticketing"}
