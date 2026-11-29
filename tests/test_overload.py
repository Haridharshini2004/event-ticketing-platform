"""Overload behaviour: fail fast with 503 Retry-After, never hang or 500."""
import threading
import time

from sqlalchemy import select, text

from src.core.config import settings
from src.core.db import SessionLocal
from src.event.models.event import TicketType


def test_booking_gives_up_fast_when_the_row_is_locked(make_sale, client, auth):
    """Someone holds the hot ticket-type row (a stuck transaction, a long
    payout). A booking must return 503 within lock_timeout, not hang."""
    sale = make_sale(stock=5)
    locked, release = threading.Event(), threading.Event()

    def hold_lock():
        with SessionLocal() as db:
            db.execute(select(TicketType).where(TicketType.id == sale.ticket_type_id).with_for_update())
            locked.set()
            release.wait(10)
            db.rollback()

    holder = threading.Thread(target=hold_lock)
    holder.start()
    locked.wait(5)
    try:
        started = time.monotonic()
        response = client.post(f"/api/v1/events/{sale.event_id}/reservations",
                               json={"ticket_quantity": 1, "ticket_type_id": str(sale.ticket_type_id)},
                               headers={**auth(sale.user.id), "Idempotency-Key": "k"})
        elapsed = time.monotonic() - started
    finally:
        release.set()
        holder.join()
    assert response.status_code == 503 and response.headers["Retry-After"]
    assert elapsed < settings.DB_LOCK_TIMEOUT_MS / 1000 + 2
    # The failed attempt released its idempotency claim: a retry succeeds.
    retry = client.post(f"/api/v1/events/{sale.event_id}/reservations",
                        json={"ticket_quantity": 1, "ticket_type_id": str(sale.ticket_type_id)},
                        headers={**auth(sale.user.id), "Idempotency-Key": "k"})
    assert retry.status_code == 200
    assert "overload_rejections_total" in client.get("/metrics").text


def test_runaway_query_is_cancelled(monkeypatch):
    from sqlalchemy.exc import OperationalError
    with SessionLocal() as db:
        db.execute(text("SET statement_timeout = 200"))
        started = time.monotonic()
        try:
            db.execute(text("SELECT pg_sleep(5)"))
            raise AssertionError("query was not cancelled")
        except OperationalError as e:
            assert e.orig.pgcode == "57014"
        assert time.monotonic() - started < 2


def test_saturated_worker_sheds_load_but_keeps_health_checks(client, monkeypatch):
    monkeypatch.setattr(settings, "MAX_IN_FLIGHT_REQUESTS", 0)
    shed = client.get("/api/v1/events/")
    assert shed.status_code == 503 and shed.headers["Retry-After"] == "1"
    assert client.get("/health/live").status_code == 200  # never shed
    monkeypatch.setattr(settings, "MAX_IN_FLIGHT_REQUESTS", 200)
    assert client.get("/api/v1/events/").status_code == 200  # counter recovered
