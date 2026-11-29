"""Circuit breakers: fail fast during a partner outage, probe, recover."""
import time

import httpx
import pytest

from src.core.circuit_breaker import CircuitBreaker, CircuitOpenError
from src.core.exceptions import ServiceUnavailableException


def failing():
    raise httpx.ConnectError("down")


def test_opens_after_threshold_then_fails_fast():
    breaker = CircuitBreaker("test-open", threshold=3, window=60, cooldown=30)
    calls = []

    def flaky():
        calls.append(1)
        failing()

    for _ in range(3):
        with pytest.raises(httpx.ConnectError):
            breaker.call(flaky)
    assert breaker.state() == "open"
    with pytest.raises(CircuitOpenError):
        breaker.call(flaky)
    assert len(calls) == 3  # the 4th call never reached the partner


def test_half_open_lets_one_probe_through_and_recovers(monkeypatch):
    breaker = CircuitBreaker("test-probe", threshold=1, window=60, cooldown=1)
    with pytest.raises(httpx.ConnectError):
        breaker.call(failing)
    assert breaker.state() == "open"
    time.sleep(1.1)
    assert breaker.state() == "half_open"

    # A failed probe reopens it at once...
    with pytest.raises(httpx.ConnectError):
        breaker.call(failing)
    assert breaker.state() == "open"
    time.sleep(1.1)
    # ...and a successful one closes it.
    assert breaker.call(lambda: "ok") == "ok"
    assert breaker.state() == "closed"
    assert breaker.call(lambda: "again") == "again"


def test_state_is_shared_across_instances():
    """Two workers, two breaker objects, one Redis: both see the outage."""
    worker_a = CircuitBreaker("shared", threshold=2)
    worker_b = CircuitBreaker("shared", threshold=2)
    for breaker in (worker_a, worker_b):  # one failure each
        with pytest.raises(httpx.ConnectError):
            breaker.call(failing)
    with pytest.raises(CircuitOpenError):
        worker_a.call(lambda: "never runs")


def test_breaker_steps_aside_when_redis_is_down(monkeypatch):
    from redis.exceptions import ConnectionError as RedisConnectionError

    from src.core.redis import redis_client

    def down(*args, **kwargs):
        raise RedisConnectionError("down")
    monkeypatch.setattr(redis_client, "execute_command", down)
    assert CircuitBreaker("no-redis").call(lambda: "still works") == "still works"


def test_razorpay_outage_returns_503_without_calling_razorpay(monkeypatch):
    from src.payment import razorpay
    calls = []

    def outage(*args, **kwargs):
        calls.append(1)
        raise httpx.ConnectTimeout("timed out")
    monkeypatch.setattr(razorpay.httpx, "request", outage)
    for _ in range(5):
        with pytest.raises(Exception):  # noqa: B017 - InternalInvariantError
            razorpay.RazorpayClient.fetch_payment("pay_1")
    with pytest.raises(ServiceUnavailableException, match="temporarily unavailable"):
        razorpay.RazorpayClient.fetch_payment("pay_1")
    assert len(calls) == 5


def test_razorpay_4xx_does_not_trip_the_circuit(monkeypatch):
    from src.payment import razorpay
    monkeypatch.setattr(razorpay.httpx, "request", lambda *a, **k: httpx.Response(
        400, request=httpx.Request("GET", "https://api.razorpay.com/v1/x")))
    for _ in range(10):
        with pytest.raises(Exception):  # noqa: B017
            razorpay.RazorpayClient.fetch_payment("bad")
    assert razorpay.RAZORPAY_CIRCUIT.state() == "closed"


def test_webhook_to_a_dead_receiver_is_deferred_without_burning_attempts(make_sale, monkeypatch):
    import uuid

    from src.core.config import settings
    from src.core.db import SessionLocal
    from src.webhook import tasks
    from src.webhook.models import WebhookDelivery
    from src.webhook.schemas import WebhookSchema
    from src.webhook.services import WebhookService
    from tests.test_access import purchase
    from tests.test_correctness import reserve

    monkeypatch.setattr(settings, "WEBHOOK_ALLOW_PRIVATE_TARGETS", True)
    scheduled, posts = [], []
    monkeypatch.setattr(tasks.deliver_webhook, "apply_async",
                        lambda args, **kw: scheduled.append(args[0]))
    monkeypatch.setattr(tasks.httpx, "post", lambda url, **kw: posts.append(url) or failing())

    sale = make_sale(stock=10)
    with SessionLocal() as db:
        WebhookService.create(db, WebhookSchema(target_url="http://dead.test/hook"), sale.user.id)
    for _ in range(6):
        purchase(sale, reserve(sale))
    deliveries = list(dict.fromkeys(scheduled))  # one per booking

    for delivery_id in deliveries:
        tasks.deliver_webhook(delivery_id)
    assert len(posts) == 5  # the circuit opened after 5 failures; the 6th never dialed out
    with SessionLocal() as db:
        sixth = db.get(WebhookDelivery, uuid.UUID(deliveries[5]))
        assert sixth.attempt_count == 0 and sixth.status == "pending"
        assert "circuit open" in sixth.last_error
