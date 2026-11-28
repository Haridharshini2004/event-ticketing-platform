from concurrent.futures import ThreadPoolExecutor

from src.core.db import SessionLocal
from src.core.exceptions import IdempotencyConflictException
from src.event.services.ticket_pass import TicketPassService, pass_code
from tests.test_access import purchase
from tests.test_correctness import reserve


def test_my_reservations_show_event_price_and_status(make_sale, client, auth):
    sale = make_sale(stock=2)
    paid, unpaid = reserve(sale), reserve(sale)
    purchase(sale, paid)

    rows = client.get("/api/v1/reservations/me", headers=auth(sale.user.id)).json()
    by_id = {row["id"]: row for row in rows}
    assert by_id[str(paid)]["status"] == "completed"
    assert by_id[str(unpaid)]["status"] == "confirmed"
    assert by_id[str(paid)]["event_name"] == "e"
    assert by_id[str(paid)]["total_price"] == "10.00"


def test_qr_only_for_owner_of_paid_reservation(make_sale, client, auth):
    sale, other = make_sale(stock=2), make_sale(stock=1)
    paid, unpaid = reserve(sale), reserve(sale)
    purchase(sale, paid)

    qr = client.get(f"/api/v1/reservations/{paid}/qr", headers=auth(sale.user.id))
    assert qr.status_code == 200 and qr.content.startswith(b"\x89PNG")
    assert client.get(f"/api/v1/reservations/{unpaid}/qr",
                      headers=auth(sale.user.id)).status_code == 400
    assert client.get(f"/api/v1/reservations/{paid}/qr",
                      headers=auth(other.user.id)).status_code == 404


def test_checkin_rejects_forgery_reuse_and_wrong_event(make_sale, client, auth):
    sale, other_event = make_sale(stock=2), make_sale(stock=1)
    paid, unpaid = reserve(sale), reserve(sale)
    purchase(sale, paid)
    url = f"/api/v1/events/{sale.event_id}/checkin"
    organizer = auth(sale.user.id)  # make_sale's user organizes the event

    forged = pass_code(paid)[:-1] + ("0" if pass_code(paid)[-1] != "0" else "1")
    assert client.post(url, json={"code": forged}, headers=organizer).status_code == 400
    assert client.post(url, json={"code": pass_code(unpaid)},
                       headers=organizer).status_code == 400
    # Only the organizer can scan, and only passes for their own event.
    assert client.post(url, json={"code": pass_code(paid)},
                       headers=auth(other_event.user.id)).status_code == 404
    assert client.post(f"/api/v1/events/{other_event.event_id}/checkin",
                       json={"code": pass_code(paid)},
                       headers=auth(other_event.user.id)).status_code == 404

    first = client.post(url, json={"code": pass_code(paid)}, headers=organizer)
    assert first.status_code == 200, first.text
    assert first.json()["ticket_quantity"] == 1
    again = client.post(url, json={"code": pass_code(paid)}, headers=organizer)
    assert again.status_code == 409 and "Already checked in" in again.json()["detail"]


def test_two_gates_scanning_the_same_pass_admit_it_once(make_sale):
    sale = make_sale(stock=1)
    paid = reserve(sale)
    purchase(sale, paid)

    def scan(_):
        with SessionLocal() as db:
            try:
                TicketPassService.check_in(db, sale.event_id, pass_code(paid))
                return True
            except IdempotencyConflictException:
                return False

    with ThreadPoolExecutor(8) as pool:
        assert sum(pool.map(scan, range(8))) == 1


def test_organizer_sees_only_own_events_and_payment_config(make_sale, client, auth):
    mine, _theirs = make_sale(stock=1), make_sale(stock=1)  # another organizer's event
    events = client.get("/api/v1/events/mine", headers=auth(mine.user.id)).json()
    assert [e["id"] for e in events] == [str(mine.event_id)]
    assert client.get("/api/v1/events/mine").status_code == 401

    config = client.get("/api/v1/payments/config").json()
    assert config == {"provider": "fake", "currency": "INR", "razorpay_key_id": ""}


def test_emailed_qr_is_the_signed_entry_pass(make_sale, monkeypatch):
    import asyncio

    from src.event import background_tasks
    sale = make_sale(stock=1)
    paid = reserve(sale)
    purchase(sale, paid)

    encoded, sent = [], []
    real_qr = background_tasks.generate_qr_code
    monkeypatch.setattr(background_tasks, "generate_qr_code",
                        lambda text: encoded.append(text) or real_qr(text))

    async def capture(self, message, template_name=None):
        sent.append(message)
    monkeypatch.setattr(background_tasks.FastMail, "send_message", capture)

    asyncio.run(background_tasks.send_email(sale.user.id, paid))
    assert encoded == [pass_code(paid)]  # scannable at the door
    assert sent[0].subject == "Your tickets" and len(sent[0].attachments) == 1
