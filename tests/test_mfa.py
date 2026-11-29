"""Two-factor sign-in: setup, the two-step login, replay and brute-force
protection, recovery codes."""
import time

from sqlalchemy import select

from src.account.models import User
from src.auth import totp
from src.core.db import SessionLocal
from tests.test_auth import GOOD, bearer, device, web_login
from tests.test_hardening import set_password


def setup_and_enable(client, h, now=None):
    secret = client.post("/api/v1/auth/2fa/setup", headers=h).json()["secret"]
    code = totp.hotp(secret, totp.current_step(now))
    response = client.post("/api/v1/auth/2fa/enable", json={"code": code}, headers=h)
    assert response.status_code == 200, response.text
    return secret, response.json()["recovery_codes"]


def account(make_sale):
    sale = make_sale(stock=1)
    return set_password(sale.user.id, GOOD)


def test_setup_requires_a_working_code_and_stores_secret_encrypted(make_sale):
    email = account(make_sale)
    client = device()
    h = bearer(web_login(client, email))
    setup = client.post("/api/v1/auth/2fa/setup", headers=h).json()
    assert setup["otpauth_uri"].startswith("otpauth://totp/TicketFlow:") and setup["qr_png_base64"]
    assert client.post("/api/v1/auth/2fa/enable", json={"code": "000000"}, headers=h).status_code == 400
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == email))
        assert setup["secret"] not in (user.totp_secret_enc or "")  # encrypted at rest
        assert user.totp_enabled_at is None  # not active until proven
    code = totp.hotp(setup["secret"], totp.current_step())
    codes = client.post("/api/v1/auth/2fa/enable", json={"code": code}, headers=h).json()["recovery_codes"]
    assert len(codes) == 10 and len(set(codes)) == 10
    assert client.get("/api/v1/account/users/profile", headers=h).json()["mfa_enabled"]


def test_two_step_login_and_code_replay(make_sale):
    email = account(make_sale)
    client = device()
    secret, _ = setup_and_enable(client, bearer(web_login(client, email)), now=time.time() - 30)

    fresh = device()
    first = web_login(fresh, email)
    assert first.status_code == 200 and first.json()["mfa_required"] is True
    assert "tf_refresh" not in first.headers.get("set-cookie", "")  # no session yet
    challenge = first.json()["mfa_token"]
    code = totp.hotp(secret, totp.current_step())
    done = fresh.post("/api/v1/auth/login/2fa", json={"mfa_token": challenge, "code": code})
    assert done.status_code == 200 and "tf_refresh" in done.headers["set-cookie"]

    # The same code can't be used again, even within its 30 seconds.
    again = device().post("/api/v1/auth/login/2fa", json={
        "mfa_token": web_login(device(), email).json()["mfa_token"], "code": code})
    assert again.status_code == 400 and "already used" in again.json()["detail"]

    # API-token login is refused for 2FA accounts (it can't ask for a code).
    assert device().post("/api/v1/auth/token", data={"username": email, "password": GOOD}).status_code == 401


def test_challenge_tokens_cannot_be_forged_or_swapped(make_sale):
    email = account(make_sale)
    client = device()
    token_response = web_login(client, email)
    secret, _ = setup_and_enable(client, bearer(token_response))
    access_token = token_response.json()["access_token"]
    # An access token is a valid JWT, but not a challenge.
    swapped = device().post("/api/v1/auth/login/2fa", json={
        "mfa_token": access_token, "code": totp.hotp(secret, totp.current_step())})
    assert swapped.status_code == 401


def test_brute_force_is_rate_limited_and_recovery_codes_work_once(make_sale):
    email = account(make_sale)
    client = device()
    _, codes = setup_and_enable(client, bearer(web_login(client, email)))
    challenge = web_login(device(), email).json()["mfa_token"]
    statuses = [device().post("/api/v1/auth/login/2fa", json={"mfa_token": challenge, "code": "123456"})
                .status_code for _ in range(6)]
    assert statuses[:5] == [400] * 5 and statuses[5] == 429

    from src.core.redis import redis_client
    for key in redis_client.scan_iter("ratelimit:mfa:*"):
        redis_client.delete(key)
    ok = device().post("/api/v1/auth/login/2fa", json={"mfa_token": challenge, "code": codes[0]})
    assert ok.status_code == 200
    reuse = device().post("/api/v1/auth/login/2fa", json={
        "mfa_token": web_login(device(), email).json()["mfa_token"], "code": codes[0]})
    assert reuse.status_code == 400


def test_disable_needs_a_code(make_sale):
    email = account(make_sale)
    client = device()
    h = bearer(web_login(client, email))
    secret, codes = setup_and_enable(client, h, now=time.time() - 30)
    assert client.post("/api/v1/auth/2fa/disable", json={"code": "999999"}, headers=h).status_code == 400
    assert client.post("/api/v1/auth/2fa/disable", json={"code": codes[3]}, headers=h).status_code == 204
    assert web_login(device(), email).json().get("mfa_required") is None  # back to one step
