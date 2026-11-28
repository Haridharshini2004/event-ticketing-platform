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
