"""The audit trail: what's recorded, that it commits atomically with the
action, and who can read it."""
import pytest
from sqlalchemy import select

from src.account.models import User
from src.audit.models import AuditEvent
from src.core.db import SessionLocal
from tests.test_access import purchase
from tests.test_auth import GOOD, device, web_login
from tests.test_correctness import reserve
from tests.test_hardening import set_password


def actions(actor_id=None):
    with SessionLocal() as db:
        query = select(AuditEvent).order_by(AuditEvent.created_at)
        if actor_id:
            query = query.where(AuditEvent.actor_id == actor_id)
        return [(e.action, e) for e in db.scalars(query)]


def test_logins_are_recorded_with_request_context(make_sale):
    sale = make_sale(stock=1)
    email = set_password(sale.user.id, GOOD)
    client = device()
    web_login(client, email, "wrong password!")
    response = client.post("/api/v1/auth/login", json={"email": email, "password": GOOD},
                           headers={"User-Agent": "pytest-browser", "X-Request-ID": "req-123"})
    assert response.status_code == 200
    events = actions()
    failed = next(e for a, e in events if a == "auth.login_failed")
    assert failed.details == {"email": email} and failed.actor_id is None
    login = next(e for a, e in events if a == "auth.login")
    assert login.actor_id == sale.user.id
    assert login.user_agent == "pytest-browser" and login.request_id == "req-123"
    assert login.ip_address  # testclient


def test_refund_and_its_audit_record_commit_together(make_sale, monkeypatch):
    from src.core.exceptions import InternalInvariantError
    from src.event.services.cancellation import CancellationService
    from src.webhook import services as webhook_services
    sale = make_sale(stock=1)
    rid = reserve(sale)
    purchase(sale, rid)

    def boom(*args, **kwargs):
        raise InternalInvariantError("crash after the refund was written")
    monkeypatch.setattr(webhook_services.WebhookService, "record_booking", staticmethod(boom))
    with SessionLocal() as db, pytest.raises(InternalInvariantError):
        CancellationService.cancel_booking(db, rid, sale.user.id)
    assert not [a for a, _ in actions() if a == "booking.refunded"]  # rolled back together

    monkeypatch.undo()
    with SessionLocal() as db:
        CancellationService.cancel_booking(db, rid, sale.user.id)
    refunded = [e for a, e in actions() if a == "booking.refunded"]
    assert len(refunded) == 1 and refunded[0].details["amount"] == "10.00"


def test_admin_can_query_audit_log_and_users_see_their_own_activity(make_sale, client, auth):
    user, admin = make_sale(stock=1), make_sale(stock=1)
    with SessionLocal() as db:
        db.get(User, admin.user.id).is_superuser = True
        db.commit()
    email = set_password(user.user.id, GOOD)
    web_login(device(), email)
    client.post("/api/v1/account/roles/", json={"name": "staff", "code": "STF"},
                headers=auth(admin.user.id))

    assert client.get("/api/v1/admin/audit", headers=auth(user.user.id)).status_code == 403
    everything = client.get("/api/v1/admin/audit", headers=auth(admin.user.id)).json()
    assert {"auth.login", "admin.role_created"} <= {e["action"] for e in everything}
    only_admin = client.get("/api/v1/admin/audit?action=admin.", headers=auth(admin.user.id)).json()
    assert [e["action"] for e in only_admin] == ["admin.role_created"]

    mine = client.get("/api/v1/auth/activity", headers=auth(user.user.id)).json()
    assert [e["action"] for e in mine] == ["auth.login"]
    assert client.get("/api/v1/auth/activity", headers=auth(admin.user.id)).json() == []
