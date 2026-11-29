"""Promo codes: discounts, limits under concurrency, giving uses back."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from decimal import Decimal

import pytest
from sqlalchemy import select, update

from src.core.db import SessionLocal
from src.core.exceptions import BadRequestException
from src.event.schemas.reservation import ReservationSchema
from src.event.services.cancellation import CancellationService
from src.event.services.reservation import ReservationService
from src.promo.models import PromoCode
from src.promo.service import PromoService
from tests.test_access import purchase


def make_code(sale, code="SAVE20", percent=20, uses=5):
    with SessionLocal() as db:
        return PromoService.create(db, sale.event_id, code, percent, uses, None).id


def book(sale, quantity=1, code="save20"):
    with SessionLocal() as db:
        return ReservationService.create_reservations(db, sale.event_id, sale.user, ReservationSchema(
            ticket_quantity=quantity, ticket_type_id=sale.ticket_type_id, promo_code=code)).id


def used(promo_id):
    with SessionLocal() as db:
        return db.scalar(select(PromoCode.used_count).where(PromoCode.id == promo_id))


def test_discount_flows_through_checkout_payment_and_refund(make_sale, client, auth):
    sale = make_sale(stock=5)
    make_code(sale)
    rid = book(sale, quantity=2)  # 2 x 10.00, 20% off -> 16.00, case-insensitive code
    summary = client.get(f"/api/v1/reservations/{rid}/checkout", headers=auth(sale.user.id)).json()
    assert summary["discount"] == "4.00" and summary["total_price"] == "16.00"
    with pytest.raises(BadRequestException, match="exactly 16.00"):
        purchase(sale, rid, amount="20.00")  # the full price is no longer right
    purchase(sale, rid, amount="16.00")
    with SessionLocal() as db:
        assert CancellationService.cancel_booking(db, rid, sale.user.id)["refunded_amount"] == "16.00"


def test_thirty_buyers_race_for_five_uses(make_sale):
    sale = make_sale(stock=50)
    promo_id = make_code(sale, uses=5)

    def attempt(_):
        try:
            book(sale)
            return True
        except BadRequestException:
            return False

    with ThreadPoolExecutor(15) as pool:
        assert sum(pool.map(attempt, range(30))) == 5
    assert used(promo_id) == 5


def test_uses_come_back_when_holds_expire_or_bookings_cancel(make_sale):
    sale = make_sale(stock=5)
    promo_id = make_code(sale, uses=1)
    rid = book(sale)
    with pytest.raises(BadRequestException, match="fully used"):
        book(sale)
    with SessionLocal() as db:
        CancellationService.cancel_booking(db, rid, sale.user.id)
    assert used(promo_id) == 0
    rid = book(sale)
    from src.event.models.reservation import Reservation
    with SessionLocal() as db:
        db.execute(update(Reservation).where(Reservation.id == rid).values(expires_at=datetime(2020, 1, 1)))
        db.commit()
        ReservationService.release_expired_reservations(db)
    assert used(promo_id) == 0


def test_invalid_and_expired_codes_and_organizer_endpoints(make_sale, client, auth):
    sale, other = make_sale(stock=5), make_sale(stock=1)
    base = f"/api/v1/events/{sale.event_id}/promo_codes/"
    body = {"code": "early", "percent_off": 15, "max_uses": 10}
    assert client.post(base, json=body, headers=auth(other.user.id)).status_code == 404
    assert client.post(base, json={**body, "percent_off": 100}, headers=auth(sale.user.id)).status_code == 422
    assert client.post(base, json=body, headers=auth(sale.user.id)).status_code == 201
    assert client.post(base, json=body, headers=auth(sale.user.id)).status_code == 409
    quote = client.get(f"{base}EARLY/quote?ticket_type_id={sale.ticket_type_id}&quantity=3",
                       headers=auth(other.user.id)).json()
    assert (quote["subtotal"], quote["discount"], quote["total"]) == ("30.00", "4.50", "25.50")
    with pytest.raises(BadRequestException, match="isn't valid"):
        book(sale, code="NOPE")
    with SessionLocal() as db:
        db.execute(update(PromoCode).values(expires_at=datetime(2020, 1, 1)))
        db.commit()
    with pytest.raises(BadRequestException, match="expired"):
        book(sale, code="EARLY")
    assert client.get(base, headers=auth(sale.user.id)).json()[0]["used_count"] == 0
    assert Decimal(quote["discount"]) == Decimal("4.50")
