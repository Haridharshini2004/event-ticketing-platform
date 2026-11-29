"""Waitlist notifications and day-before reminders."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pytest
from sqlalchemy import update

from src.core.db import SessionLocal
from src.core.exceptions import BadRequestException
from src.event.models.event import Event
from src.event.services.cancellation import CancellationService
from src.notify import email
from src.waitlist import tasks
from src.waitlist.service import ReminderService, WaitlistService
from tests.test_access import purchase
from tests.test_correctness import reserve


@pytest.fixture(autouse=True)
def inline_tasks(monkeypatch):
    email.outbox.clear()
    # Run notifications inline instead of through the broker.
    monkeypatch.setattr(tasks, "enqueue_released", lambda released: [
        tasks.notify_released(str(tt), n) for tt, n in released])
    yield
    email.outbox.clear()


def join(sale, user):
    with SessionLocal() as db:
        return WaitlistService.join(db, sale.event_id, sale.ticket_type_id, user.id)


def test_waitlist_is_first_come_first_served(make_sale):
    sale = make_sale(stock=1)
    rid = reserve(sale)
    purchase(sale, rid)
    with pytest.raises(BadRequestException, match="still available"):
        join(make_sale(stock=1), sale.user)  # other event isn't sold out
    fans = [make_sale(stock=1).user for _ in range(3)]
    assert [join(sale, f) for f in fans] == [1, 2, 3]
    assert join(sale, fans[1]) == 2  # joining twice doesn't jump the queue

    with SessionLocal() as db:
        CancellationService.cancel_booking(db, rid, sale.user.id)  # one ticket back
    assert len(email.outbox) == 1 and "Tickets available" in email.outbox[0]["subject"]
    with SessionLocal() as db:
        assert WaitlistService.position(db, sale.ticket_type_id, fans[0].id) == 0  # notified
        assert WaitlistService.position(db, sale.ticket_type_id, fans[1].id) == 1  # next up


def test_concurrent_notifiers_never_email_anyone_twice(make_sale):
    sale = make_sale(stock=1)
    purchase(sale, reserve(sale))
    for _ in range(6):
        join(sale, make_sale(stock=1).user)
    email.outbox.clear()

    def notify(_):
        with SessionLocal() as db:
            return WaitlistService.notify_released(db, sale.ticket_type_id, 2)
    with ThreadPoolExecutor(3) as pool:
        assert sum(pool.map(notify, range(3))) == 6
    assert len({m["to"] for m in email.outbox}) == len(email.outbox) == 6


def test_cancelled_event_does_not_email_the_waitlist(make_sale):
    sale = make_sale(stock=1)
    purchase(sale, reserve(sale))
    join(sale, make_sale(stock=1).user)
    with SessionLocal() as db:
        event = db.get(Event, sale.event_id)
        CancellationService.cancel_event(db, event, "storm")
        CancellationService.refund_canceled_event(db, sale.event_id)
    assert email.outbox == []


def test_reminders_go_out_once_to_ticket_holders_only(make_sale):
    sale = make_sale(stock=3)
    purchase(sale, reserve(sale))
    reserve(sale)  # an unpaid hold gets no reminder
    with SessionLocal() as db:
        db.execute(update(Event).values(start_time=datetime.utcnow() + timedelta(hours=20),
                                        end_time=datetime.utcnow() + timedelta(hours=23)))
        db.commit()
    with SessionLocal() as db:
        assert ReminderService.send_due(db) == 1
        assert ReminderService.send_due(db) == 0  # never twice
    assert email.outbox[0]["subject"].startswith("Tomorrow:")


def test_waitlist_api(make_sale, client, auth):
    sale, fan = make_sale(stock=1), make_sale(stock=1)
    purchase(sale, reserve(sale))
    url = f"/api/v1/events/{sale.event_id}/ticket_types/{sale.ticket_type_id}/waitlist"
    assert client.post(url, headers=auth(fan.user.id)).json() == {"waiting": True, "position": 1}
    assert client.get(url, headers=auth(fan.user.id)).json()["waiting"]
    assert client.delete(url, headers=auth(fan.user.id)).status_code == 204
    assert client.get(url, headers=auth(fan.user.id)).json() == {"waiting": False, "position": 0}
