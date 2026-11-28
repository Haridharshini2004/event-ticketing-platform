from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from src.core.config import settings
from src.core.db import SessionLocal
from src.core.exceptions import IdempotencyConflictException, NoEnoughTicketException
from src.core.idempotency import IdempotencyService
from src.event.models.event import Ticket, TicketType
from src.event.schemas.reservation import PurchaseRequestSchema, ReservationSchema
from src.event.services.reservation import ReservationService
from src.event.services.stock import StockService
from src.ledger.models import LedgerEntry
from src.ledger.services import LedgerService

STRATEGIES = ["db_lock", "redis_atomic"]


def reserve(sale):
    with SessionLocal() as db:
        return ReservationService.create_reservations(
            db, sale.event_id, sale.user,
            ReservationSchema(ticket_quantity=1, ticket_type_id=sale.ticket_type_id),
        ).id


def pay(sale, reservation_id):
    with SessionLocal() as db:
        try:
            ReservationService.purchase_tickets(
                db, sale.user, reservation_id,
                PurchaseRequestSchema(payment_method="card", amount=Decimal("10.00")),
            )
            return True
        except IdempotencyConflictException:
            return False


def stock_state(sale):
    with SessionLocal() as db:
        remaining = db.get(TicketType, sale.ticket_type_id).remaining_tickets
        sold = db.scalar(select(func.count(Ticket.id))
                         .where(Ticket.ticket_type_id == sale.ticket_type_id))
        return remaining, sold


@pytest.mark.parametrize("strategy", STRATEGIES)
def test_no_overselling_under_concurrency(strategy, make_sale, monkeypatch):
    monkeypatch.setattr(settings, "STOCK_STRATEGY", strategy)
    sale = make_sale(stock=10)

    def attempt(_):
        try:
            reserve(sale)
            return True
        except NoEnoughTicketException:
            return False

    with ThreadPoolExecutor(30) as pool:
        results = list(pool.map(attempt, range(30)))

    assert sum(results) == 10
    assert stock_state(sale) == (0, 10)


def test_db_rejects_overselling_when_redis_has_drifted(make_sale, monkeypatch):
    monkeypatch.setattr(settings, "STOCK_STRATEGY", "redis_atomic")
    sale = make_sale(stock=1)
    StockService.seed(sale.ticket_type_id, 100)

    reserve(sale)
    with pytest.raises(NoEnoughTicketException):
        reserve(sale)

    assert stock_state(sale) == (0, 1)


def test_idempotency_replays_without_rerunning():
    calls = []

    def work():
        calls.append(1)
        return {"n": len(calls)}

    first = IdempotencyService.execute("user-a:/x", "key", b"{}", work)
    retry = IdempotencyService.execute("user-a:/x", "key", b"{}", work)
    other_user = IdempotencyService.execute("user-b:/x", "key", b"{}", work)

    assert first == ({"n": 1}, False)
    assert retry == ({"n": 1}, True)
    assert other_user == ({"n": 2}, False)
    with pytest.raises(IdempotencyConflictException):
        IdempotencyService.execute("user-a:/x", "key", b'{"changed":1}', work)


def test_reservation_is_charged_only_once(make_sale):
    sale = make_sale(stock=1)
    reservation_id = reserve(sale)

    with ThreadPoolExecutor(6) as pool:
        results = list(pool.map(lambda _: pay(sale, reservation_id), range(6)))

    assert sum(results) == 1


def test_ledger_balances_and_payout_settles_once(make_sale):
    sale = make_sale(stock=5)
    reservations = [reserve(sale) for _ in range(5)]
    with ThreadPoolExecutor(5) as pool:
        assert all(pool.map(lambda r: pay(sale, r), reservations))

    def payout(_):
        with SessionLocal() as db:
            return LedgerService.settle_organizer_payout(
                db, sale.event_id, sale.user.id).settled_transaction_count

    with ThreadPoolExecutor(4) as pool:
        assert sum(pool.map(payout, range(4))) == 5

    with SessionLocal() as db:
        totals = dict(db.execute(
            select(LedgerEntry.direction, func.sum(LedgerEntry.amount))
            .group_by(LedgerEntry.direction)).all())
        entry_count = db.execute(select(func.count(LedgerEntry.id))).scalar()

    assert totals["debit"] == totals["credit"] == Decimal("100.00")
    assert entry_count == 5 * 2 + 5 * 4
