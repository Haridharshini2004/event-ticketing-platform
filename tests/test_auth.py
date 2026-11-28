"""Web sessions (refresh-token rotation), password reset and password policy."""
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from src.auth import routes as auth_routes
from src.auth.models import PasswordResetToken, RefreshToken
from src.auth.password_policy import validate_password
from src.core.db import SessionLocal
from src.core.exceptions import BadRequestException
from src.main import app
from tests.test_hardening import set_password

FETCH = {"X-Requested-With": "fetch"}
GOOD = "correct horse battery"


def device():
    return TestClient(app)


def web_login(client, email, password=GOOD):
    return client.post("/api/v1/auth/login", json={"email": email, "password": password})


def refresh(client):
    return client.post("/api/v1/auth/refresh", headers=FETCH)


def bearer(response):
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.fixture
def account(make_sale):
    sale = make_sale(stock=1)
    return set_password(sale.user.id, GOOD)


def age_rotations(seconds=60):
    """Pretends every rotation happened `seconds` ago (past the grace window)."""
    with SessionLocal() as db:
        db.execute(update(RefreshToken).where(RefreshToken.replaced_at.isnot(None))
                   .values(replaced_at=datetime.utcnow() - timedelta(seconds=seconds)))
        db.commit()


def test_login_sets_a_locked_down_refresh_cookie(account):
    response = web_login(device(), account)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["token_type"] == "bearer" and body["expires_in"] > 0
    assert body["user"]["email"] == account
    cookie = response.headers["set-cookie"].lower()
    assert "tf_refresh=" in cookie and "httponly" in cookie
    assert "samesite=strict" in cookie and "path=/api/v1/auth" in cookie
    # The refresh token never appears in the body, where scripts could read it.
    assert "tf_refresh" not in response.text


def test_refresh_rotates_and_reuse_revokes_the_whole_session(account):
    client = device()
    web_login(client, account)
    stolen = client.cookies.get("tf_refresh")

    rotated = refresh(client)
    assert rotated.status_code == 200
    assert client.cookies.get("tf_refresh") != stolen
    assert client.get("/api/v1/account/users/profile", headers=bearer(rotated)).status_code == 200

    age_rotations()
    attacker = device()
    attacker.cookies.set("tf_refresh", stolen, path="/api/v1/auth")
    assert refresh(attacker).status_code == 401
    # Reuse revoked the family, so the legitimate client is signed out too:
    # the thief's window ends at the user's next refresh.
    assert refresh(client).status_code == 401


def test_recently_rotated_token_is_honoured_not_treated_as_theft(account):
    """Two tabs refreshing at once, or a refresh response lost because the
    user navigated away: the browser presents the token rotated moments ago.
    Within the reuse interval that must not sign the user out."""
    client = device()
    web_login(client, account)
    old = client.cookies.get("tf_refresh")
    assert refresh(client).status_code == 200           # rotated; response "lost"
    lost = device()
    lost.cookies.set("tf_refresh", old, path="/api/v1/auth")
    assert refresh(lost).status_code == 200             # still signed in
    assert refresh(lost).status_code == 200             # and keeps working
    assert refresh(client).status_code == 200
    token = refresh(client)
    sessions = client.get("/api/v1/auth/sessions", headers=bearer(token)).json()
    assert len(sessions) == 1  # still one device, however many live tokens
    with SessionLocal() as db:  # no theft alarm was raised
        from src.audit.models import AuditEvent
        assert not db.scalar(select(AuditEvent).where(AuditEvent.action == "auth.refresh_token_reuse"))


def test_refresh_requires_the_fetch_header_and_a_cookie(account):
    client = device()
    web_login(client, account)
    assert client.post("/api/v1/auth/refresh").status_code == 403  # no header
    assert refresh(device()).status_code == 401                    # no cookie


def test_logout_ends_only_this_device(account):
    laptop, phone = device(), device()
    web_login(laptop, account), web_login(phone, account)
    assert laptop.post("/api/v1/auth/logout", headers=FETCH).status_code == 204
    assert refresh(laptop).status_code == 401
    assert refresh(phone).status_code == 200


def test_sessions_can_be_listed_and_revoked(account):
    laptop, phone = device(), device()
    web_login(laptop, account)
    token = web_login(phone, account)
    sessions = phone.get("/api/v1/auth/sessions", headers=bearer(token)).json()
    assert len(sessions) == 2 and sum(s["current"] for s in sessions) == 1
    other = next(s for s in sessions if not s["current"])
    assert phone.delete(f"/api/v1/auth/sessions/{other['id']}",
                        headers=bearer(token)).status_code == 204
    assert refresh(laptop).status_code == 401
    assert refresh(phone).status_code == 200


def test_logout_everywhere_kills_refresh_and_access_tokens(account):
    laptop, phone = device(), device()
    web_login(laptop, account)
    token = web_login(phone, account)
    assert phone.post("/api/v1/auth/logout-all", headers=bearer(token)).status_code == 204
    assert refresh(laptop).status_code == 401
    assert phone.get("/api/v1/account/users/profile", headers=bearer(token)).status_code == 401


def test_password_reset_flow(account, monkeypatch):
    sent = []

    async def capture(email, link):
        sent.append((email, link))
    monkeypatch.setattr(auth_routes, "send_reset_email", capture)
    client, other_device = device(), device()
    web_login(other_device, account)

    url = "/api/v1/auth/password-reset/request"
    unknown = client.post(url, json={"email": "nobody@example.com"})
    known = client.post(url, json={"email": account})
    assert unknown.status_code == known.status_code == 202
    assert unknown.json() == known.json()  # no account enumeration
    assert len(sent) == 1 and sent[0][0] == account
    token = sent[0][1].split("token=")[1]

    confirm = "/api/v1/auth/password-reset/confirm"
    assert client.post(confirm, json={"token": token, "new_password": "password1"}).status_code == 400
    assert client.post(confirm, json={"token": token,
                                      "new_password": "a new long phrase"}).status_code == 204
    # Single use, old password dead, every existing session signed out.
    assert client.post(confirm, json={"token": token,
                                      "new_password": "another phrase here"}).status_code == 400
    assert web_login(device(), account).status_code == 401
    assert web_login(device(), account, "a new long phrase").status_code == 200
    assert refresh(other_device).status_code == 401


def test_reset_links_expire_and_newer_ones_void_older(account, monkeypatch):
    sent = []

    async def capture(email, link):
        sent.append(link.split("token=")[1])
    monkeypatch.setattr(auth_routes, "send_reset_email", capture)
    client = device()
    for _ in range(2):
        client.post("/api/v1/auth/password-reset/request", json={"email": account})
    first, second = sent
    confirm = "/api/v1/auth/password-reset/confirm"
    assert client.post(confirm, json={"token": first, "new_password": "brand new phrase"}).status_code == 400
    with SessionLocal() as db:
        db.execute(update(PasswordResetToken).values(expires_at=datetime(2020, 1, 1)))
        db.commit()
    assert client.post(confirm, json={"token": second, "new_password": "brand new phrase"}).status_code == 400


@pytest.mark.parametrize("password, reason", [
    ("short1", "at least"),
    ("password123", "too common"),
    ("aaaaaaaaaa", "too common"),
    ("priya-loves-music", "username or email"),
    ("x" * 73, "too long"),
])
def test_password_policy_rejects(password, reason):
    with pytest.raises(BadRequestException, match=reason):
        validate_password(password, email="priya@example.com", username="priya")


def test_password_policy_accepts_passphrases():
    validate_password("correct horse battery staple", email="a@b.com", username="sam")
    validate_password("मेरा पासवर्ड बहुत लंबा", email="a@b.com", username="sam")
