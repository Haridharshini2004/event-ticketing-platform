"""Cancelling bookings and events: refunds, seats back on sale, ledger
consistency, and races with check-in, payouts and payment."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from sqlalchemy import func, select, update

from src.core.db import SessionLocal
from src.core.exceptions import BadRequestException, IdempotencyConflictException
from src.event import tasks
from src.event.models.event import Event
from src.event.models.reservation import Reservation, Transaction
from src.event.services.cancellation import CancellationService
from src.event.services.ticket_pass import TicketPassService, pass_code
from src.ledger.models import LedgerAccount, LedgerEntry
from src.ledger.repositories import LedgerEntryRepository
from src.ledger.services import LedgerService
from tests.test_access import purchase
from tests.test_correctness import reserve, stock_state


def cancel(sale, reservation_id, user=None):
    with SessionLocal() as db:
        return CancellationService.cancel_booking(db, reservation_id, (user or sale.user).id)


def status_of(reservation_id):
    with SessionLocal() as db:
        return db.get(Reservation, reservation_id).status.value.removeprefix("reservation_status_")


def balance(owner_type, owner_id=None, name=None):
    with SessionLocal() as db:
        account = db.scalar(select(LedgerAccount).where(
            LedgerAccount.owner_type == owner_type,
            LedgerAccount.owner_id == owner_id if owner_id else LedgerAccount.name == name))
        return LedgerEntryRepository.get_balance(db, account.id) if account else Decimal("0")


def clearing_total():
    with SessionLocal() as db:
        return db.scalar(select(func.coalesce(func.sum(LedgerAccount.balance), 0)).where(
            LedgerAccount.name.like("platform_clearing:%")))


def ledger_is_balanced():
    """Debits equal credits, and every running balance equals its entries."""
    with SessionLocal() as db:
        for account in db.scalars(select(LedgerAccount)):
            assert account.balance == LedgerEntryRepository.sum_entries(db, account.id), account
    with SessionLocal() as db:
        totals = dict(db.execute(select(LedgerEntry.direction, func.sum(LedgerEntry.amount))
                                 .group_by(LedgerEntry.direction)).all())
    return totals.get("debit") == totals.get("credit")


def test_cancelling_a_hold_releases_seats_without_a_refund(make_sale):
    sale = make_sale(stock=2)
    rid = reserve(sale)
    assert stock_state(sale) == (1, 1)
    assert cancel(sale, rid) == {"status": "canceled", "refunded_amount": "0.00"}
    assert stock_state(sale) == (2, 0) and status_of(rid) == "canceled"
    with pytest.raises(IdempotencyConflictException):
        cancel(sale, rid)


def test_refund_before_payout_reverses_the_purchase(make_sale):
    sale = make_sale(stock=2)
    rid = reserve(sale)
    purchase(sale, rid)
    assert balance("customer", sale.user.id) == Decimal("-10.00")

    assert cancel(sale, rid) == {"status": "refunded", "refunded_amount": "10.00"}
    assert status_of(rid) == "refunded" and stock_state(sale) == (2, 0)
    assert balance("customer", sale.user.id) == 0
    assert clearing_total() == 0
    assert ledger_is_balanced()
    with SessionLocal() as db:
        transaction = db.scalar(select(Transaction).where(Transaction.reservation_id == rid))
        assert transaction.payment_status.value.endswith("refunded") and transaction.refunded_at


def test_refund_after_payout_claws_back_from_organizer_and_fee(make_sale):
    sale = make_sale(stock=1)  # make_sale's user organizes and buys
    rid = reserve(sale)
    purchase(sale, rid)
    with SessionLocal() as db:
        LedgerService.settle_organizer_payout(db, sale.event_id, sale.user.id)
    assert balance("organizer", sale.user.id) == Decimal("9.50")

    cancel(sale, rid)
    assert balance("organizer", sale.user.id) == 0
    assert balance("platform", name="platform_revenue") == 0
    assert balance("customer", sale.user.id) == 0
    assert ledger_is_balanced()


def test_payout_skips_refunded_bookings(make_sale):
    sale = make_sale(stock=2)
    kept, refunded = reserve(sale), reserve(sale)
    purchase(sale, kept), purchase(sale, refunded)
    cancel(sale, refunded)
    with SessionLocal() as db:
        payout = LedgerService.settle_organizer_payout(db, sale.event_id, sale.user.id)
    assert payout.settled_transaction_count == 1 and payout.total_payout_amount == Decimal("9.50")


def test_cancellation_rules(make_sale):
    sale, other = make_sale(stock=3), make_sale(stock=1)
    from src.core.exceptions import NotFoundException
    rid = reserve(sale)
    purchase(sale, rid)
    with pytest.raises(NotFoundException):
        cancel(sale, rid, user=other.user)

    with SessionLocal() as db:
        TicketPassService.check_in(db, sale.event_id, pass_code(rid))
    with pytest.raises(BadRequestException, match="already been used"):
        cancel(sale, rid)

    late = reserve(sale)
    purchase(sale, late)
    with SessionLocal() as db:
        db.execute(update(Event).values(start_time=datetime.utcnow() + timedelta(hours=2),
                                        end_time=datetime.utcnow() + timedelta(hours=4)))
        db.commit()
    with pytest.raises(BadRequestException, match="hours before"):
        cancel(sale, late)


def test_cancel_and_checkin_racing_only_one_wins(make_sale):
    sale = make_sale(stock=1)
    rid = reserve(sale)
    purchase(sale, rid)

    def attempt(kind):
        try:
            with SessionLocal() as db:
                if kind == "cancel":
                    CancellationService.cancel_booking(db, rid, sale.user.id)
                else:
                    TicketPassService.check_in(db, sale.event_id, pass_code(rid))
            return kind
        except (BadRequestException, IdempotencyConflictException):
            return None

    with ThreadPoolExecutor(8) as pool:
        winners = [w for w in pool.map(attempt, ["cancel", "checkin"] * 4) if w]
    assert len(winners) == 1
    with SessionLocal() as db:
        refunds = db.scalar(select(func.count()).select_from(Transaction)
                            .where(Transaction.refunded_at.isnot(None)))
    assert refunds == (1 if winners == ["cancel"] else 0)
    assert ledger_is_balanced()


def test_cancelling_an_event_refunds_everyone_and_stops_sales(make_sale, client, auth, monkeypatch):
    from types import SimpleNamespace

    from src.event.routes import event as event_routes
    # Run the background refund inline (calling a task runs it synchronously).
    monkeypatch.setattr(event_routes, "refund_canceled_event", SimpleNamespace(
        delay=lambda event_id: tasks.refund_canceled_event(event_id)))
    sale = make_sale(stock=5)
    paid = [reserve(sale) for _ in range(3)]
    for rid in paid:
        purchase(sale, rid)
    hold = reserve(sale)

    other = make_sale(stock=1)
    url = f"/api/v1/events/{sale.event_id}/cancel"
    assert client.post(url, json={}, headers=auth(other.user.id)).status_code == 404
    response = client.post(url, json={"reason": "Venue flooded"}, headers=auth(sale.user.id))
    assert response.status_code == 202, response.text

    assert [status_of(r) for r in paid] == ["refunded"] * 3 and status_of(hold) == "canceled"
    assert stock_state(sale) == (5, 0) and ledger_is_balanced()
    assert balance("customer", sale.user.id) == 0
    # No new sales, no payment on an old hold, hidden from the public list.
    with pytest.raises(BadRequestException, match="cancelled"):
        reserve(sale)
    ids = {e["id"] for e in client.get("/api/v1/events/").json()}
    assert str(sale.event_id) not in ids
    detail = client.get(f"/api/v1/events/{sale.event_id}").json()
    assert detail["canceled_at"] and detail["cancel_reason"] == "Venue flooded"
    assert client.post(url, json={}, headers=auth(sale.user.id)).status_code == 409
    with SessionLocal() as db:  # rerunning the sweep finds nothing left to do
        assert CancellationService.refund_canceled_event(db, sale.event_id) == 0


def test_razorpay_refund_failure_records_nothing(make_sale, monkeypatch):
    from src.core.exceptions import InternalInvariantError
    from src.payment.models import PaymentOrder
    from src.payment.razorpay import RazorpayClient
    sale = make_sale(stock=1)
    rid = reserve(sale)
    purchase(sale, rid)
    with SessionLocal() as db:  # make it look like a Razorpay payment
        tx = db.scalar(select(Transaction).where(Transaction.reservation_id == rid))
        tx.payment_method = "razorpay"
        db.add(PaymentOrder(reservation_id=rid, user_id=sale.user.id, provider="razorpay",
                            provider_order_id="order_1", amount=tx.amount, currency="INR",
                            status="paid", provider_payment_id="pay_1", transaction_id=tx.id))
        db.commit()

    def down(payment_id):
        raise InternalInvariantError("Razorpay unreachable")
    monkeypatch.setattr(RazorpayClient, "refund_payment", staticmethod(down))
    with pytest.raises(InternalInvariantError):
        cancel(sale, rid)
    assert status_of(rid) == "completed" and stock_state(sale) == (0, 1)  # untouched

    gateway = MagicMock(return_value={"id": "rfnd_1"})
    monkeypatch.setattr(RazorpayClient, "refund_payment", staticmethod(gateway))
    assert cancel(sale, rid)["status"] == "refunded"
    gateway.assert_called_once_with("pay_1")
    with SessionLocal() as db:
        assert db.scalar(select(Transaction.provider_refund_id)
                         .where(Transaction.reservation_id == rid)) == "rfnd_1"


def test_my_tickets_says_what_can_be_cancelled(make_sale, client, auth):
    sale = make_sale(stock=2)
    paid, hold = reserve(sale), reserve(sale)
    purchase(sale, paid)
    rows = {r["id"]: r for r in client.get("/api/v1/reservations/me", headers=auth(sale.user.id)).json()}
    assert rows[str(paid)]["can_cancel"] and rows[str(paid)]["refundable_until"]
    assert rows[str(hold)]["can_cancel"]
    assert client.post(f"/api/v1/reservations/{paid}/cancel",
                       headers=auth(sale.user.id)).json()["status"] == "refunded"
    rows = {r["id"]: r for r in client.get("/api/v1/reservations/me", headers=auth(sale.user.id)).json()}
    assert rows[str(paid)]["status"] == "refunded" and not rows[str(paid)]["can_cancel"]
