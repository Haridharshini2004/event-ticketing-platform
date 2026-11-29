"""Email verification: link lifecycle, and booking requires it."""
from datetime import datetime

import pytest
from sqlalchemy import update

from src.account.models import User
from src.auth.models import EmailVerificationToken
from src.core.db import SessionLocal
from src.notify import email
from tests.test_access import _make_role


@pytest.fixture(autouse=True)
def clean_outbox():
    email.outbox.clear()
    yield
    email.outbox.clear()


def signup(client, name="newfan"):
    body = {"username": name, "email": f"{name}@example.com", "role_id": str(_make_role(True)),
            "password": "long enough phrase", "confirm_password": "long enough phrase"}
    assert client.post("/api/v1/account/users/", json=body).status_code == 201
    token = client.post("/api/v1/auth/token", data={"username": body["email"],
                                                     "password": body["password"]}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def link_token():
    return email.outbox[-1]["body"].split("token=")[1].split()[0]


def test_new_accounts_must_verify_before_booking(client, make_sale):
    sale = make_sale(stock=1)
    h = signup(client)
    assert client.get("/api/v1/account/users/profile", headers=h).json()["email_verified"] is False
    assert "Confirm your TicketFlow email" in email.outbox[0]["subject"]

    url = f"/api/v1/events/{sale.event_id}/reservations"
    body = {"ticket_quantity": 1, "ticket_type_id": str(sale.ticket_type_id)}
    blocked = client.post(url, json=body, headers={**h, "Idempotency-Key": "a"})
    assert blocked.status_code == 403 and "Verify your email" in blocked.json()["detail"]

    assert client.post("/api/v1/auth/verify-email", json={"token": link_token()}).status_code == 204
    assert client.get("/api/v1/account/users/profile", headers=h).json()["email_verified"] is True
    assert client.post(url, json=body, headers={**h, "Idempotency-Key": "b"}).status_code == 200


def test_links_are_single_use_expire_and_resend_voids_old(client):
    h = signup(client)
    first = link_token()
    assert client.post("/api/v1/auth/verify-email/resend", headers=h).status_code == 202
    second = link_token()
    assert client.post("/api/v1/auth/verify-email", json={"token": first}).status_code == 400
    with SessionLocal() as db:
        db.execute(update(EmailVerificationToken).values(expires_at=datetime(2020, 1, 1)))
        db.commit()
    assert client.post("/api/v1/auth/verify-email", json={"token": second}).status_code == 400
    client.post("/api/v1/auth/verify-email/resend", headers=h)
    third = link_token()
    assert client.post("/api/v1/auth/verify-email", json={"token": third}).status_code == 204
    assert client.post("/api/v1/auth/verify-email", json={"token": third}).status_code == 400
    again = client.post("/api/v1/auth/verify-email/resend", headers=h).json()
    assert again["detail"].startswith("Your email is already")


def test_support_script_verifies(client):
    from scripts.verify_email import main
    signup(client, "support1")
    assert main("support1@example.com") == 0
    with SessionLocal() as db:
        assert db.query(User).filter_by(email="support1@example.com").one().email_verified_at
