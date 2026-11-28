from datetime import datetime
from decimal import Decimal

import pytest
from sqlalchemy import update

from src.core.db import SessionLocal
from src.core.exceptions import BadRequestException, NotFoundException
from src.event.models.reservation import Reservation
from src.event.schemas.reservation import PurchaseRequestSchema, ReservationSchema
from src.event.services.reservation import ReservationService
from tests.test_correctness import reserve, stock_state


def purchase(sale, reservation_id, user=None, amount="10.00"):
    with SessionLocal() as db:
        ReservationService.purchase_tickets(
            db, user or sale.user, reservation_id,
            PurchaseRequestSchema(payment_method="card", amount=Decimal(amount)))


def test_payment_checks_owner_amount_and_expiry(make_sale):
    sale, other = make_sale(stock=2), make_sale(stock=1)
    reservation_id = reserve(sale)

    with pytest.raises(NotFoundException):
        purchase(sale, reservation_id, user=other.user)
    with pytest.raises(BadRequestException):
        purchase(sale, reservation_id, amount="0.01")

    with SessionLocal() as db:
        db.execute(update(Reservation).values(expires_at=datetime(2020, 1, 1)))
        db.commit()
    with pytest.raises(BadRequestException):
        purchase(sale, reservation_id)

    with SessionLocal() as db:
        assert ReservationService.release_expired_reservations(db) == 1
    assert stock_state(sale) == (2, 0)


def test_quantity_must_be_positive(make_sale):
    sale = make_sale(stock=1)
    with pytest.raises(ValueError):
        ReservationSchema(ticket_quantity=-5, ticket_type_id=sale.ticket_type_id)


def test_event_creation_sets_organizer_and_only_owner_can_edit(
    make_sale, client, auth
):
    owner, other = make_sale(stock=1), make_sale(stock=1)
    body = {"name": "n", "description": "d", "location": "l", "venue": "v",
            "total_tickets": 1, "start_time": "2027-01-01T10:00:00",
            "end_time": "2027-01-01T12:00:00"}

    assert client.post("/api/v1/events/", json=body).status_code == 401
    created = client.post("/api/v1/events/", json=body, headers=auth(owner.user.id))
    assert created.status_code == 200, created.text

    url = f"/api/v1/events/{created.json()['id']}"
    assert client.patch(url, json={"name": "x"},
                        headers=auth(other.user.id)).status_code == 404
    assert client.patch(url, json={"name": "x"},
                        headers=auth(owner.user.id)).status_code == 200


def test_ledger_account_is_private(make_sale, client, auth):
    sale, other = make_sale(stock=1), make_sale(stock=1)
    purchase(sale, reserve(sale))

    from sqlalchemy import select

    from src.ledger.models import LedgerAccount
    with SessionLocal() as db:
        account_id = db.scalar(select(LedgerAccount.id).where(
            LedgerAccount.owner_id == sale.user.id))

    url = f"/api/v1/ledger/accounts/{account_id}/balance"
    assert client.get(url).status_code == 401
    assert client.get(url, headers=auth(other.user.id)).status_code == 404
    assert client.get(url, headers=auth(sale.user.id)).json()["balance"] == "-10.00"


def _make_role(self_assignable):
    from src.account.models import Role
    with SessionLocal() as db:
        role = Role(name="x", code="X", self_assignable=self_assignable)
        db.add(role)
        db.commit()
        return role.id


def _make_admin(sale):
    from src.account.models import User
    with SessionLocal() as db:
        db.get(User, sale.user.id).is_superuser = True
        db.commit()


def test_signup_only_accepts_self_assignable_roles(client):
    body = {"username": "newbie", "email": "newbie@example.com",
            "password": "long enough phrase", "confirm_password": "long enough phrase"}
    assert client.post("/api/v1/account/users/",
                       json={**body, "role_id": str(_make_role(False))}).status_code == 400
    created = client.post("/api/v1/account/users/",
                          json={**body, "role_id": str(_make_role(True))})
    assert created.status_code == 201, created.text
    assert created.json()["is_superuser"] is False


def test_admin_only_endpoints(make_sale, client, auth):
    user, admin = make_sale(stock=1), make_sale(stock=1)
    _make_admin(admin)
    role = {"name": "staff", "code": "STF"}
    lookup = {"type": "t", "value": "v", "name": "n", "description": "",
              "remark": ""}

    for method, url, body in [
        ("post", "/api/v1/account/roles/", role),
        ("get", "/api/v1/account/users/", None),
        ("post", "/api/v1/core/data_lookups", lookup),
    ]:
        assert client.request(method, url, json=body).status_code == 401
        assert client.request(method, url, json=body,
                              headers=auth(user.user.id)).status_code == 403
        assert client.request(method, url, json=body,
                              headers=auth(admin.user.id)).status_code == 200, url

    assert client.get("/api/v1/core/data_lookups").status_code == 401
    assert client.get(f"/api/v1/account/users/{admin.user.id}",
                      headers=auth(user.user.id)).status_code == 404
    assert client.get(f"/api/v1/account/users/{user.user.id}",
                      headers=auth(user.user.id)).status_code == 200


def test_event_reservations_visible_to_organizer_only(make_sale, client, auth):
    organizer, buyer = make_sale(stock=2), make_sale(stock=1)
    url = f"/api/v1/events/{organizer.event_id}/reservations"
    assert client.get(url).status_code == 401
    assert client.get(url, headers=auth(buyer.user.id)).status_code == 404
    assert client.get(url, headers=auth(organizer.user.id)).status_code == 200


def test_signup_validates_username_and_duplicates(client):
    role_id = str(_make_role(True))
    body = {"username": "dupe", "email": "dupe@example.com", "role_id": role_id,
            "password": "long enough phrase", "confirm_password": "long enough phrase"}
    assert client.post("/api/v1/account/users/",
                       json={**body, "username": "waytoolongname"}).status_code == 422
    assert client.post("/api/v1/account/users/", json=body).status_code == 201
    dup_email = client.post("/api/v1/account/users/", json={**body, "username": "other"})
    assert dup_email.status_code == 400 and "email" in dup_email.json()["detail"]
    dup_name = client.post("/api/v1/account/users/",
                           json={**body, "email": "other@example.com"})
    assert dup_name.status_code == 400 and "username" in dup_name.json()["detail"]
