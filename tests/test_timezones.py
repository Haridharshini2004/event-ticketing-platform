"""An event's times are wall-clock times at the venue."""
import hashlib
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest
from sqlalchemy import update

from src.auth.password_policy import validate_password
from src.core.config import settings
from src.core.db import SessionLocal
from src.core.exceptions import BadRequestException
from src.event.models.event import Event
from src.event.services.cancellation import refund_deadline
from tests.test_access import purchase
from tests.test_correctness import reserve
from tests.test_validation import new_event


def wall_clock(zone, **offset):
    return datetime.now(ZoneInfo(zone)).replace(tzinfo=None) + timedelta(**offset)


def move(sale, zone, ends_in_hours):
    end = wall_clock(zone, hours=ends_in_hours)
    with SessionLocal() as db:
        db.execute(update(Event).where(Event.id == sale.event_id).values(
            timezone=zone, start_time=end - timedelta(minutes=30), end_time=end))
        db.commit()


# +14 and -11: read as UTC, each of these would give the opposite answer.
@pytest.mark.parametrize("zone,ends_in,bookable", [
    ("Pacific/Kiritimati", -1, False), ("Pacific/Pago_Pago", 1, True)])
def test_booking_and_listing_use_the_venue_clock(make_sale, client, auth, zone, ends_in, bookable):
    sale = make_sale(stock=2)
    move(sale, zone, ends_in)
    listed = [e["id"] for e in client.get("/api/v1/events/").json()]
    assert (str(sale.event_id) in listed) is bookable
    response = client.post(
        f"/api/v1/events/{sale.event_id}/reservations",
        headers={**auth(sale.user.id), "Idempotency-Key": "k"},
        json={"ticket_type_id": str(sale.ticket_type_id), "ticket_quantity": 1})
    assert response.status_code == (200 if bookable else 400), response.text


def test_refund_deadline_is_in_utc():
    event = Event(start_time=datetime(2027, 3, 10, 18), timezone="Asia/Kolkata")
    assert refund_deadline(event) == datetime(2027, 3, 9, 12, 30)


def test_legacy_zone_names_and_aware_times(make_sale, client, auth):
    sale = make_sale(stock=1)
    response = client.post("/api/v1/events/", headers=auth(sale.user.id), json=new_event(
        timezone="Asia/Calcutta", start_time="2027-03-01T04:30:00Z",
        end_time="2027-03-01T12:00:00"))
    assert response.status_code == 200, response.text
    assert response.json()["timezone"] == "Asia/Kolkata"
    assert response.json()["start_time"] == "2027-03-01T10:00:00"


@pytest.mark.parametrize("zone", ["Mars/Olympus", "../etc/passwd", ""])
def test_unknown_zone_is_refused(make_sale, client, auth, zone):
    sale = make_sale(stock=1)
    created = client.post("/api/v1/events/", headers=auth(sale.user.id),
                          json=new_event(timezone=zone))
    patched = client.patch(f"/api/v1/events/{sale.event_id}", headers=auth(sale.user.id),
                           json={"timezone": zone})
    assert created.status_code in (400, 422), created.text
    assert patched.status_code in (400, 422), patched.text


@pytest.mark.parametrize("path", [
    "/api/v1/events/mine", "/api/v1/webhooks/", "/api/v1/events/{event}/promo_codes/"])
def test_lists_are_paged(make_sale, client, auth, path):
    sale = make_sale(stock=1)
    url = path.format(event=sale.event_id)
    assert client.get(url, params={"limit": 0}, headers=auth(sale.user.id)).status_code == 422
    assert client.get(url, params={"offset": 1}, headers=auth(sale.user.id)).json() == []


def test_breached_passwords_are_rejected(monkeypatch):
    password, seen = "correct horse battery staple", []
    digest = hashlib.sha1(password.encode()).hexdigest().upper()

    def fake_get(url, **kwargs):
        seen.append(url)
        return httpx.Response(200, text=f"{digest[5:]}:7", request=httpx.Request("GET", url))

    monkeypatch.setattr(settings, "PASSWORD_BREACH_CHECK_ENABLED", True)
    monkeypatch.setattr(httpx, "get", fake_get)
    with pytest.raises(BadRequestException, match="data breach"):
        validate_password(password)
    assert seen[0].endswith("/" + digest[:5])  # only the prefix is sent

    def down(url, **kwargs):
        raise httpx.ConnectError("down")

    monkeypatch.setattr(httpx, "get", down)
    validate_password(password)  # fails open


def test_list_is_ordered_by_the_actual_moment(make_sale, client):
    first, second = make_sale(stock=1), make_sale(stock=1)
    # 10:00 in Kiritimati (+14) happens a day before 09:00 in Pago Pago (-11).
    with SessionLocal() as db:
        for sale, zone, hour in ((first, "Pacific/Kiritimati", 10), (second, "Pacific/Pago_Pago", 9)):
            db.execute(update(Event).where(Event.id == sale.event_id).values(
                timezone=zone, start_time=datetime(2027, 5, 1, hour),
                end_time=datetime(2027, 5, 1, hour + 1)))
        db.commit()
    ids = [e["id"] for e in client.get("/api/v1/events/").json()]
    assert ids == [str(first.event_id), str(second.event_id)]


def test_an_event_that_is_over_cannot_be_created(make_sale, client, auth):
    sale = make_sale(stock=1)
    response = client.post("/api/v1/events/", headers=auth(sale.user.id), json=new_event(
        start_time="2020-01-01T10:00:00", end_time="2020-01-01T12:00:00"))
    assert response.status_code == 400, response.text


def test_a_hold_cannot_be_paid_after_the_event_ended(make_sale):
    sale = make_sale(stock=1)
    reservation_id = reserve(sale)
    move(sale, "UTC", -1)
    with pytest.raises(BadRequestException, match="ended"):
        purchase(sale, reservation_id)
