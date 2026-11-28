import uuid

import pytest

from src.core.config import settings
from src.core.db import SessionLocal
from src.core.exceptions import ForbiddenException, NoEnoughTicketException
from src.event.models.event import Event
from src.event.repositories.event import EventRepository
from src.event.services.waiting_queue import WaitingQueueService
from src.event.tasks import admit_from_waiting_queues
from tests.test_correctness import reserve


def test_queue_admits_in_order_and_one_admission_buys_once(make_sale, monkeypatch):
    monkeypatch.setattr(settings, "WAITING_QUEUE_ADMIT_BATCH_SIZE", 1)
    sale = make_sale(stock=5)
    with SessionLocal() as db:
        db.get(Event, sale.event_id).high_demand = True
        db.commit()

    with pytest.raises(ForbiddenException):
        reserve(sale)

    later = uuid.uuid4()
    WaitingQueueService.join(sale.event_id, sale.user.id)
    assert WaitingQueueService.join(sale.event_id, later)["position"] == 2

    admit_from_waiting_queues()
    assert WaitingQueueService.status(sale.event_id, sale.user.id)["status"] == "admitted"
    assert WaitingQueueService.status(sale.event_id, later)["position"] == 1

    reserve(sale)
    with pytest.raises(ForbiddenException):
        reserve(sale)


def test_failed_reservation_keeps_admission(make_sale):
    sale = make_sale(stock=1)
    with pytest.raises(NoEnoughTicketException):
        WaitingQueueService.join(sale.event_id, sale.user.id)
        WaitingQueueService.admit_batch(sale.event_id)
        with WaitingQueueService.consume_admission(sale.event_id, sale.user.id):
            raise NoEnoughTicketException()
    status = WaitingQueueService.status(sale.event_id, sale.user.id)
    assert status["status"] == "admitted"


def test_reads_are_cached_and_invalidated(make_sale, client, auth, monkeypatch):
    sale = make_sale(stock=3)
    calls = []
    original = EventRepository.get_events
    monkeypatch.setattr(EventRepository, "get_events",
                        lambda db, *args: calls.append(1) or original(db, *args))

    assert client.get("/api/v1/events/").status_code == 200
    client.get("/api/v1/events/")
    assert len(calls) == 1

    client.patch(f"/api/v1/events/{sale.event_id}", json={"name": "renamed"},
                 headers=auth(sale.user.id))
    assert client.get("/api/v1/events/").json()[0]["name"] == "renamed"
    assert len(calls) == 2

    url = f"/api/v1/events/{sale.event_id}/ticket_types"
    assert client.get(url).json()[0]["remaining_tickets"] == 3
    reserve(sale)
    assert client.get(url).json()[0]["remaining_tickets"] == 2
