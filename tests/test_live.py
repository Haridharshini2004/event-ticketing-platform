"""Live availability over WebSockets, fanned out through Redis pub/sub."""
import json

import pytest

from src.core.config import settings
from src.core.db import SessionLocal
from src.event.services.cancellation import CancellationService
from tests.test_correctness import reserve


@pytest.fixture(autouse=True)
def live_updates_on(monkeypatch):
    monkeypatch.setattr(settings, "LIVE_UPDATES_ENABLED", True)


def next_stock_message(ws):
    while True:
        message = ws.receive_json()
        if message["type"] == "stock":
            return message


def test_viewers_see_bookings_and_cancellations_live(make_sale, client):
    sale = make_sale(stock=3)
    with client.websocket_connect(f"/api/v1/events/{sale.event_id}/live") as ws:
        assert ws.receive_json() == {"type": "ready"}
        rid = reserve(sale)  # booked by "someone else", e.g. another API worker
        assert next_stock_message(ws)["remaining"] == {str(sale.ticket_type_id): 2}
        with SessionLocal() as db:
            CancellationService.cancel_booking(db, rid, sale.user.id)
        assert next_stock_message(ws)["remaining"] == {str(sale.ticket_type_id): 3}


def test_updates_are_scoped_to_one_event(make_sale, client):
    watched, other = make_sale(stock=2), make_sale(stock=2)
    with client.websocket_connect(f"/api/v1/events/{watched.event_id}/live") as ws:
        ws.receive_json()
        reserve(other)   # a different event: must not be delivered here
        reserve(watched)
        message = next_stock_message(ws)
        assert list(message["remaining"]) == [str(watched.ticket_type_id)]
        assert json.dumps(message).count(str(other.ticket_type_id)) == 0


def test_seat_maps_get_taken_seats(make_sale, client):
    from tests.test_seating import book, layout, seats
    sale = make_sale(stock=4)
    layout(sale, 1, 4)
    with client.websocket_connect(f"/api/v1/events/{sale.event_id}/live") as ws:
        ws.receive_json()
        book(sale, "A2")
        assert next_stock_message(ws)["taken_seats"] == [str(seats(sale)["A2"]["id"])]


def test_a_burst_of_bookings_is_coalesced_into_one_update(make_sale, client, monkeypatch):
    from src.event import live
    published = []
    real = live._publish_now
    monkeypatch.setattr(live, "_publish_now", lambda e: (published.append(e), real(e)))
    sale = make_sale(stock=20)
    with client.websocket_connect(f"/api/v1/events/{sale.event_id}/live") as ws:
        ws.receive_json()
        for _ in range(10):
            reserve(sale)
        message = next_stock_message(ws)
        while message["remaining"][str(sale.ticket_type_id)] != 10:  # final state arrives
            message = next_stock_message(ws)
    assert len(published) < 10  # not one publish per booking
