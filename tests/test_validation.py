"""Bad input is a 4xx with a reason, never a 500 or a silently wrong row."""
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

from src.account.models import User
from src.core.db import SessionLocal
from src.event.models.event import Event
from src.main import app


@pytest.fixture
def api():
    # Report server errors as responses, as a real client would see them.
    return TestClient(app, raise_server_exceptions=False)


def new_event(**changes):
    return {"name": "n", "description": "d", "location": "l", "venue": "v", "total_tickets": 5,
            "start_time": "2027-03-01T10:00:00", "end_time": "2027-03-01T12:00:00", **changes}


@pytest.mark.parametrize("field", ["name", "start_time", "end_time", "total_tickets", "high_demand"])
def test_event_patch_rejects_explicit_null(make_sale, api, auth, field):
    sale = make_sale(stock=2)
    response = api.patch(f"/api/v1/events/{sale.event_id}", json={field: None},
                         headers=auth(sale.user.id))
    assert response.status_code == 422, response.text


@pytest.mark.parametrize("field", ["name", "price", "total_tickets"])
def test_ticket_type_patch_rejects_explicit_null(make_sale, api, auth, field):
    sale = make_sale(stock=2)
    response = api.patch(f"/api/v1/events/{sale.event_id}/ticket_types/{sale.ticket_type_id}",
                         json={field: None}, headers=auth(sale.user.id))
    assert response.status_code == 422, response.text


def test_event_times_with_offsets_are_stored_as_utc(make_sale, api, auth):
    sale = make_sale(stock=2)
    response = api.post("/api/v1/events/", headers=auth(sale.user.id), json=new_event(
        start_time="2027-03-01T10:00:00+05:30", end_time="2027-03-01T12:00:00+05:30"))
    assert response.status_code == 200, response.text
    assert response.json()["start_time"] == "2027-03-01T04:30:00"


def test_event_patch_accepts_an_aware_time_against_a_stored_one(make_sale, api, auth):
    sale = make_sale(stock=2)
    response = api.patch(f"/api/v1/events/{sale.event_id}", headers=auth(sale.user.id),
                         json={"end_time": "2027-01-01T14:00:00Z"})
    assert response.status_code == 200, response.text
    assert response.json()["end_time"] == "2027-01-01T14:00:00"


def test_event_create_with_mixed_aware_and_naive_times(make_sale, api, auth):
    sale = make_sale(stock=2)
    response = api.post("/api/v1/events/", headers=auth(sale.user.id), json=new_event(
        start_time="2027-03-01T10:00:00Z"))
    assert response.status_code == 200, response.text


def test_malformed_ticket_type_id_is_422(make_sale, api):
    sale = make_sale(stock=2)
    response = api.get(f"/api/v1/events/{sale.event_id}/ticket_types/not-a-uuid")
    assert response.status_code == 422, response.text


@pytest.mark.parametrize("username", [None, "x" * 11, "a b", "ab"])
def test_profile_edit_validates_username(make_sale, api, auth, username):
    sale = make_sale(stock=1)
    response = api.patch("/api/v1/account/users/profile/edit", json={"username": username},
                         headers=auth(sale.user.id))
    assert response.status_code == 422, response.text


def test_profile_edit_to_a_taken_username_is_400(make_sale, api, auth):
    first, second = make_sale(stock=1), make_sale(stock=1)
    with SessionLocal() as db:
        taken = db.get(User, first.user.id).username
    response = api.patch("/api/v1/account/users/profile/edit", json={"username": taken},
                         headers=auth(second.user.id))
    assert response.status_code == 400, response.text


def test_ended_event_cannot_be_booked(make_sale, api, auth):
    sale = make_sale(stock=2)
    with SessionLocal() as db:
        db.execute(update(Event).where(Event.id == sale.event_id).values(
            start_time=datetime(2020, 1, 1, 10), end_time=datetime(2020, 1, 1, 12)))
        db.commit()
    response = api.post(f"/api/v1/events/{sale.event_id}/reservations",
                        headers={**auth(sale.user.id), "Idempotency-Key": "k1"},
                        json={"ticket_type_id": str(sale.ticket_type_id), "ticket_quantity": 1})
    assert response.status_code == 400, response.text


def test_ledger_entries_are_paged(make_sale, api, auth):
    from src.ledger.models import LedgerAccount
    from tests.test_access import purchase
    from tests.test_correctness import reserve

    sale = make_sale(stock=3)
    for _ in range(2):
        purchase(sale, reserve(sale))
    with SessionLocal() as db:
        account_id = db.query(LedgerAccount.id).filter_by(
            owner_type="customer", owner_id=sale.user.id).scalar()
    url = f"/api/v1/ledger/accounts/{account_id}/entries"
    first = api.get(url, params={"limit": 1}, headers=auth(sale.user.id)).json()
    second = api.get(url, params={"limit": 1, "offset": 1}, headers=auth(sale.user.id)).json()
    assert len(first) == len(second) == 1
    assert first[0]["id"] != second[0]["id"]


def test_losing_a_duplicate_write_race_is_409(make_sale, api, auth, monkeypatch):
    from src.account.repositories import UserRepository

    first, second = make_sale(stock=1), make_sale(stock=1)
    with SessionLocal() as db:
        taken = db.get(User, first.user.id).username
    # As if the other request committed just after our "is it taken?" check.
    monkeypatch.setattr(UserRepository, "get_user_by_username", lambda db, name: None)
    response = api.patch("/api/v1/account/users/profile/edit", json={"username": taken},
                         headers=auth(second.user.id))
    assert response.status_code == 409, response.text
