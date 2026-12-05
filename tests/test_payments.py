"""Razorpay flow against a stand-in for Razorpay's API. Signatures are real
HMACs with test secrets, so the verification code runs unmodified."""
import hashlib
import hmac
import itertools
import json
from datetime import datetime
from types import SimpleNamespace

import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, update

from src.core.config import settings
from src.core.db import SessionLocal
from src.event.models.reservation import Reservation, Transaction
from src.ledger.models import LedgerEntry
from src.payment.models import PaymentOrder
from src.payment.razorpay import RazorpayClient
from tests.test_correctness import reserve

KEY_SECRET, WEBHOOK_SECRET = "test_key_secret", "test_webhook_secret"


@pytest.fixture
def gateway(monkeypatch):
    monkeypatch.setattr(settings, "PAYMENT_PROVIDER", "razorpay")
    monkeypatch.setattr(settings, "RAZORPAY_KEY_ID", "rzp_test_x")
    monkeypatch.setattr(settings, "RAZORPAY_KEY_SECRET", SecretStr(KEY_SECRET))
    monkeypatch.setattr(settings, "RAZORPAY_WEBHOOK_SECRET", SecretStr(WEBHOOK_SECRET))

    ids = itertools.count(1)
    fake = SimpleNamespace(orders={}, payments={}, refunds=[])

    def create_order(amount, currency, receipt, notes):
        order = {"id": f"order_{next(ids)}", "amount": int(amount * 100)}
        fake.orders[order["id"]] = order
        return order

    def fetch_payment(payment_id):
        return dict(fake.payments[payment_id])

    def capture_payment(payment_id, amount, currency):
        fake.payments[payment_id]["status"] = "captured"
        return dict(fake.payments[payment_id])

    def refund_payment(payment_id):
        assert fake.payments[payment_id]["status"] != "refunded", "double refund"
        fake.payments[payment_id]["status"] = "refunded"
        fake.refunds.append(payment_id)
        return {"id": f"rfnd_{next(ids)}"}

    for name, fn in [("create_order", create_order), ("fetch_payment", fetch_payment),
                     ("capture_payment", capture_payment),
                     ("refund_payment", refund_payment)]:
        monkeypatch.setattr(RazorpayClient, name, staticmethod(fn))

    def pay(order_id, status="captured"):
        """A customer completing Checkout: returns what the browser gets."""
        payment_id = f"pay_{next(ids)}"
        fake.payments[payment_id] = {"id": payment_id, "order_id": order_id,
                                     "amount": fake.orders[order_id]["amount"],
                                     "status": status}
        signature = hmac.new(KEY_SECRET.encode(), f"{order_id}|{payment_id}".encode(),
                             hashlib.sha256).hexdigest()
        return {"razorpay_order_id": order_id, "razorpay_payment_id": payment_id,
                "razorpay_signature": signature}

    fake.pay = pay
    return fake


def webhook(client, payment, secret=WEBHOOK_SECRET):
    body = json.dumps({"event": "payment.captured", "payload": {"payment": {
        "entity": payment}}}).encode()
    signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return client.post("/api/v1/payments/razorpay/webhook", content=body,
                       headers={"X-Razorpay-Signature": signature,
                                "Content-Type": "application/json"})


def base(reservation_id):
    return f"/api/v1/reservations/{reservation_id}/payments"


def counts():
    with SessionLocal() as db:
        return (db.scalar(select(func.count(Transaction.id))),
                db.scalar(select(func.count(LedgerEntry.id))))


def test_checkout_verify_is_priced_by_server_and_idempotent(gateway, make_sale, client, auth):
    sale = make_sale(stock=1)
    rid = reserve(sale)
    headers = auth(sale.user.id)

    order = client.post(f"{base(rid)}/razorpay/order", headers=headers).json()
    assert order["amount"] == 1000 and order["currency"] == "INR"
    # A double-click reuses the open order instead of creating a second one.
    assert client.post(f"{base(rid)}/razorpay/order",
                       headers=headers).json()["order_id"] == order["order_id"]

    result = gateway.pay(order["order_id"], status="authorized")
    paid = client.post(f"{base(rid)}/razorpay/verify", json=result, headers=headers)
    assert paid.status_code == 200, paid.text
    assert paid.json()["payment_method"] == "razorpay"
    assert gateway.payments[result["razorpay_payment_id"]]["status"] == "captured"

    # The browser retrying and Razorpay's webhook both land on the same payment.
    assert client.post(f"{base(rid)}/razorpay/verify", json=result,
                       headers=headers).status_code == 200
    assert webhook(client, gateway.payments[result["razorpay_payment_id"]]).status_code == 200
    assert counts()[0] == 1 and not gateway.refunds

    # The instant fake endpoint is refused once a real gateway is configured.
    assert client.post(base(rid), json={"payment_method": "card", "amount": "10.00"},
                       headers={**headers, "Idempotency-Key": "k"}).status_code == 400


def test_bad_signatures_and_other_users_are_rejected(gateway, make_sale, client, auth):
    sale, other = make_sale(stock=1), make_sale(stock=1)
    rid = reserve(sale)
    order = client.post(f"{base(rid)}/razorpay/order", headers=auth(sale.user.id)).json()
    result = gateway.pay(order["order_id"])

    forged = {**result, "razorpay_signature": "0" * 64}
    assert client.post(f"{base(rid)}/razorpay/verify", json=forged,
                       headers=auth(sale.user.id)).status_code == 400
    assert client.post(f"{base(rid)}/razorpay/verify", json=result,
                       headers=auth(other.user.id)).status_code == 404
    assert client.post(f"{base(rid)}/razorpay/order",
                       headers=auth(other.user.id)).status_code == 404
    assert webhook(client, gateway.payments[result["razorpay_payment_id"]],
                   secret="wrong").status_code == 400
    assert counts() == (0, 0)


def test_webhook_alone_completes_the_purchase(gateway, make_sale, client, auth):
    """The customer closed the tab before the verify call."""
    sale = make_sale(stock=1)
    rid = reserve(sale)
    order = client.post(f"{base(rid)}/razorpay/order", headers=auth(sale.user.id)).json()
    result = gateway.pay(order["order_id"])

    assert webhook(client, gateway.payments[result["razorpay_payment_id"]]).status_code == 200
    with SessionLocal() as db:
        assert db.get(Reservation, rid).status.value == "reservation_status_completed"
    transactions, ledger_entries = counts()
    assert transactions == 1 and ledger_entries > 0


def test_payment_after_expiry_is_refunded_not_kept(gateway, make_sale, client, auth):
    sale = make_sale(stock=1)
    rid = reserve(sale)
    order = client.post(f"{base(rid)}/razorpay/order", headers=auth(sale.user.id)).json()
    with SessionLocal() as db:
        db.execute(update(Reservation).values(expires_at=datetime(2020, 1, 1)))
        db.commit()

    result = gateway.pay(order["order_id"])
    response = client.post(f"{base(rid)}/razorpay/verify", json=result,
                           headers=auth(sale.user.id))
    assert response.status_code == 400 and "refunded" in response.json()["detail"]
    assert gateway.refunds == [result["razorpay_payment_id"]]

    # Razorpay's webhook for the same payment must not refund it twice.
    assert webhook(client, gateway.payments[result["razorpay_payment_id"]]).status_code == 200
    assert gateway.refunds == [result["razorpay_payment_id"]]
    with SessionLocal() as db:
        assert db.scalar(select(PaymentOrder.status)) == "refunded"
    assert counts() == (0, 0)


def test_second_payment_for_a_paid_order_is_refunded(gateway, make_sale, client, auth):
    sale = make_sale(stock=1)
    rid = reserve(sale)
    order = client.post(f"{base(rid)}/razorpay/order", headers=auth(sale.user.id)).json()
    first, second = gateway.pay(order["order_id"]), gateway.pay(order["order_id"])

    assert client.post(f"{base(rid)}/razorpay/verify", json=first,
                       headers=auth(sale.user.id)).status_code == 200
    captured = dict(gateway.payments[second["razorpay_payment_id"]])
    assert webhook(client, captured).status_code == 200
    assert gateway.refunds == [second["razorpay_payment_id"]]
    # Razorpay delivers webhooks at least once; a duplicate must not refund again.
    assert webhook(client, captured).status_code == 200
    assert gateway.refunds == [second["razorpay_payment_id"]]
    assert counts()[0] == 1


def test_verify_and_webhook_racing_fulfil_once(gateway, make_sale, client, auth):
    from concurrent.futures import ThreadPoolExecutor

    from src.payment.services import PaymentService

    sale = make_sale(stock=1)
    rid = reserve(sale)
    order = client.post(f"{base(rid)}/razorpay/order", headers=auth(sale.user.id)).json()
    payment_id = gateway.pay(order["order_id"])["razorpay_payment_id"]
    with SessionLocal() as db:
        order_pk = db.scalar(select(PaymentOrder.id))

    def settle(_):
        with SessionLocal() as db:
            return PaymentService.settle(db, order_pk, payment_id).id

    with ThreadPoolExecutor(8) as pool:
        transaction_ids = set(pool.map(settle, range(8)))
    assert len(transaction_ids) == 1
    assert counts()[0] == 1 and not gateway.refunds


@pytest.fixture
def ticket_emails(monkeypatch):
    from src.event.tasks import send_ticket_email
    sent = []
    monkeypatch.setattr(send_ticket_email, "apply_async",
                        lambda args, **kwargs: sent.append(tuple(args)))
    return sent


def test_razorpay_buyers_get_their_ticket_email_once(gateway, make_sale, client, auth,
                                                     ticket_emails):
    sale = make_sale(stock=1)
    rid = reserve(sale)
    order = client.post(f"{base(rid)}/razorpay/order", headers=auth(sale.user.id)).json()
    result = gateway.pay(order["order_id"])
    client.post(f"{base(rid)}/razorpay/verify", json=result, headers=auth(sale.user.id))
    webhook(client, gateway.payments[result["razorpay_payment_id"]])  # duplicate confirmation
    assert ticket_emails == [(str(sale.user.id), str(rid))]


def test_instant_payment_sends_the_ticket_email(make_sale, ticket_emails):
    from tests.test_access import purchase
    sale = make_sale(stock=1)
    rid = reserve(sale)
    purchase(sale, rid)
    assert ticket_emails == [(str(sale.user.id), str(rid))]
