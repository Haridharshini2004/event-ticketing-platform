"""Data export and account deletion."""
from datetime import datetime, timedelta

from sqlalchemy import func, select, update

from src.account.models import User
from src.audit.models import AuditEvent
from src.core.db import SessionLocal
from src.event.models.event import Event
from src.event.models.reservation import Transaction
from src.ledger.models import LedgerEntry
from tests.test_access import purchase
from tests.test_auth import GOOD, bearer, device, refresh, web_login
from tests.test_correctness import reserve, stock_state
from tests.test_hardening import set_password


def test_export_contains_my_data_only(make_sale, client):
    sale, other = make_sale(stock=2), make_sale(stock=1)
    email = set_password(sale.user.id, GOOD)
    purchase(sale, reserve(sale))
    purchase(other, reserve(other))
    h = bearer(web_login(client, email))
    response = client.get("/api/v1/account/users/profile/export", headers=h)
    assert response.status_code == 200
    assert "attachment" in response.headers["content-disposition"]
    data = response.json()
    assert data["profile"]["email"] == email
    assert len(data["bookings"]) == 1 and len(data["payments"]) == 1
    assert data["payments"][0]["amount"] == "10.00"
    assert any(a["action"] == "auth.login" for a in data["security_activity"])


def test_deletion_is_blocked_while_holding_upcoming_tickets(make_sale, client):
    sale = make_sale(stock=1)
    email = set_password(sale.user.id, GOOD)
    purchase(sale, reserve(sale))
    h = bearer(web_login(client, email))
    url = "/api/v1/account/users/profile/delete"
    assert client.post(url, json={"password": "wrong"}, headers=h).status_code == 400
    blocked = client.post(url, json={"password": GOOD}, headers=h)
    assert blocked.status_code == 400 and "tickets for upcoming events" in blocked.json()["detail"]


def test_deletion_anonymizes_and_keeps_financial_records(make_sale, client):
    sale = make_sale(stock=3)
    email = set_password(sale.user.id, GOOD)
    paid = reserve(sale)
    purchase(sale, paid)
    hold = reserve(sale)  # an unpaid hold: its seat must come back
    with SessionLocal() as db:  # the event is over, so nothing blocks deletion
        db.execute(update(Event).values(start_time=datetime.utcnow() - timedelta(days=2),
                                        end_time=datetime.utcnow() - timedelta(days=1)))
        db.commit()
    laptop = device()
    web_login(laptop, email)
    h = bearer(web_login(client, email))
    assert stock_state(sale) == (1, 2)

    assert client.post("/api/v1/account/users/profile/delete", json={"password": GOOD},
                       headers=h).status_code == 204
    with SessionLocal() as db:
        user = db.get(User, sale.user.id)
        assert user.email.endswith("@deleted.invalid") and not user.is_active
        assert email not in str(db.scalars(select(AuditEvent.details)).all())
        # Payments and the ledger stay intact for the accounts.
        assert db.scalar(select(func.count()).select_from(Transaction)) == 1
        assert db.scalar(select(func.count()).select_from(LedgerEntry)) == 2
    assert stock_state(sale) == (2, 1)  # the hold's seat went back on sale
    assert client.get("/api/v1/account/users/profile", headers=h).status_code == 401
    assert refresh(laptop).status_code == 401  # every device signed out
    assert web_login(device(), email).status_code == 401  # can't sign in again
    assert hold  # referenced above
