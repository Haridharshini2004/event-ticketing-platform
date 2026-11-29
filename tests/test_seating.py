"""Reserved seating: layout, picking seats, and no seat sold twice."""
from concurrent.futures import ThreadPoolExecutor

import pytest

from src.core.config import settings
from src.core.db import SessionLocal
from src.core.exceptions import BadRequestException, NoEnoughTicketException
from src.event.schemas.reservation import ReservationSchema
from src.event.services.cancellation import CancellationService
from src.event.services.reservation import ReservationService
from src.event.services.seating import SeatingService
from tests.test_access import purchase


def layout(sale, rows, per_row):
    with SessionLocal() as db:
        return SeatingService.create_layout(db, sale.event_id, sale.ticket_type_id, rows, per_row)


def seats(sale):
    with SessionLocal() as db:
        return {s["label"]: s for s in SeatingService.seat_map(db, sale.event_id)[0]["seats"]}


def book(sale, *labels, user=None):
    ids = [seats(sale)[label]["id"] for label in labels]
    with SessionLocal() as db:
        return ReservationService.create_reservations(
            db, sale.event_id, user or sale.user,
            ReservationSchema(ticket_quantity=len(ids), ticket_type_id=sale.ticket_type_id,
                              seat_ids=ids)).id


def test_layout_must_match_ticket_count_and_is_labelled(make_sale):
    sale = make_sale(stock=6)
    with pytest.raises(BadRequestException, match="must match"):
        layout(sale, 2, 2)
    assert layout(sale, 2, 3) == 6
    assert list(seats(sale)) == ["A1", "A2", "A3", "B1", "B2", "B3"]
    with pytest.raises(BadRequestException, match="already has"):
        layout(sale, 3, 2)


def test_seated_booking_rules(make_sale):
    sale = make_sale(stock=4)
    layout(sale, 2, 2)
    with SessionLocal() as db, pytest.raises(BadRequestException, match="exactly 2"):
        ReservationService.create_reservations(db, sale.event_id, sale.user, ReservationSchema(
            ticket_quantity=2, ticket_type_id=sale.ticket_type_id))
    other = make_sale(stock=1)
    with SessionLocal() as db, pytest.raises(BadRequestException, match="no assigned seats"):
        ReservationService.create_reservations(db, other.event_id, other.user, ReservationSchema(
            ticket_quantity=1, ticket_type_id=other.ticket_type_id,
            seat_ids=[seats(sale)["A1"]["id"]]))

    rid = book(sale, "A1", "A2")
    assert not seats(sale)["A1"]["available"] and seats(sale)["B1"]["available"]
    with pytest.raises(NoEnoughTicketException, match="just taken"):
        book(sale, "A2", "B1")
    assert seats(sale)["B1"]["available"]  # the failed attempt held nothing

    purchase(sale, rid, amount="20.00")
    with SessionLocal() as db:
        CancellationService.cancel_booking(db, rid, sale.user.id)
    assert seats(sale)["A1"]["available"]  # cancelling frees the seats


@pytest.mark.parametrize("strategy", ["db_lock", "redis_atomic"])
def test_twenty_buyers_race_for_one_seat(make_sale, monkeypatch, strategy):
    monkeypatch.setattr(settings, "STOCK_STRATEGY", strategy)
    sale = make_sale(stock=4)
    layout(sale, 1, 4)
    seat = seats(sale)["A3"]["id"]

    def attempt(_):
        try:
            with SessionLocal() as db:
                ReservationService.create_reservations(db, sale.event_id, sale.user, ReservationSchema(
                    ticket_quantity=1, ticket_type_id=sale.ticket_type_id, seat_ids=[seat]))
            return True
        except NoEnoughTicketException:
            return False

    with ThreadPoolExecutor(20) as pool:
        assert sum(pool.map(attempt, range(20))) == 1
    from tests.test_correctness import stock_state
    assert stock_state(sale) == (3, 1)  # losers didn't leak stock


def test_my_tickets_and_api_show_seats(make_sale, client, auth):
    sale = make_sale(stock=2)
    h = auth(sale.user.id)
    url = f"/api/v1/events/{sale.event_id}/ticket_types/{sale.ticket_type_id}/seats"
    assert client.post(url, json={"rows": 1, "seats_per_row": 2},
                       headers=auth(make_sale(stock=1).user.id)).status_code == 404
    assert client.post(url, json={"rows": 1, "seats_per_row": 2}, headers=h).status_code == 201
    book(sale, "A2", "A1")
    rows = client.get("/api/v1/reservations/me", headers=h).json()
    assert rows[0]["seats"] == ["A1", "A2"]
    section = client.get(f"/api/v1/events/{sale.event_id}/seats").json()[0]
    assert [s["available"] for s in section["seats"]] == [False, False]
