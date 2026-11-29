"""Ticket transfer: the booking moves, the old pass dies, money rules hold."""
import pytest
from sqlalchemy import select

from src.account.models import User
from src.core.db import SessionLocal
from src.core.exceptions import BadRequestException, NotFoundException
from src.event.models.reservation import Reservation
from src.event.services.cancellation import CancellationService
from src.event.services.ticket_pass import TicketPassService, pass_code
from src.event.services.transfer import TransferService
from tests.test_access import purchase
from tests.test_correctness import reserve


def email_of(sale):
    with SessionLocal() as db:
        return db.get(User, sale.user.id).email


def transfer(rid, from_user, to_email):
    with SessionLocal() as db:
        return TransferService.transfer(db, rid, from_user.id, to_email)


def test_transfer_moves_booking_and_invalidates_old_pass(make_sale, client, auth):
    sale, friend = make_sale(stock=1), make_sale(stock=1)
    rid = reserve(sale)
    purchase(sale, rid)
    old_pass = pass_code(rid)

    response = client.post(f"/api/v1/reservations/{rid}/transfer",
                           json={"email": email_of(friend).upper()}, headers=auth(sale.user.id))
    assert response.status_code == 200, response.text

    mine = client.get("/api/v1/reservations/me", headers=auth(sale.user.id)).json()
    theirs = client.get("/api/v1/reservations/me", headers=auth(friend.user.id)).json()
    assert str(rid) not in {r["id"] for r in mine}
    row = next(r for r in theirs if r["id"] == str(rid))
    assert row["received_by_transfer"] and not row["can_cancel"]

    with SessionLocal() as db, pytest.raises(BadRequestException, match="transferred"):
        TicketPassService.check_in(db, sale.event_id, old_pass)  # sender's screenshot
    with SessionLocal() as db:
        version = db.get(Reservation, rid).pass_version
        TicketPassService.check_in(db, sale.event_id, pass_code(rid, version))  # recipient admitted
    assert client.get(f"/api/v1/reservations/{rid}/qr", headers=auth(sale.user.id)).status_code == 404


def test_transfer_rules(make_sale):
    sale, friend = make_sale(stock=3), make_sale(stock=1)
    hold = reserve(sale)
    with pytest.raises(BadRequestException, match="Only paid"):
        transfer(hold, sale.user, email_of(friend))
    rid = reserve(sale)
    purchase(sale, rid)
    with pytest.raises(NotFoundException):
        transfer(rid, friend.user, email_of(sale))  # not theirs to give
    with pytest.raises(BadRequestException, match="No TicketFlow account"):
        transfer(rid, sale.user, "stranger@example.com")
    with pytest.raises(BadRequestException, match="already hold"):
        transfer(rid, sale.user, email_of(sale))

    transfer(rid, sale.user, email_of(friend))
    with SessionLocal() as db, pytest.raises(BadRequestException, match="original buyer"):
        CancellationService.cancel_booking(db, rid, friend.user.id)
    transfer(rid, friend.user, email_of(sale))  # can be passed on again
    with SessionLocal() as db:
        r = db.get(Reservation, rid)
        assert r.user_id == sale.user.id and r.pass_version == 2
        assert r.transferred_from_id == sale.user.id  # still records who paid
        assert db.scalar(select(User.id).where(User.id == r.transferred_from_id))
