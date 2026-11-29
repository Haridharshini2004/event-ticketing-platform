"""Security and resilience: validation, rate limits, token revocation,
production guards, health/metrics, and behaviour with Redis down."""
from datetime import datetime

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import update

from src.account.models import User
from src.account.services import UserService
from src.core.config import Settings, settings
from src.core.db import SessionLocal
from src.core.redis import redis_client
from src.event.models.event import Event
from tests.test_correctness import stock_state

EVENT = {"name": "n", "description": "d", "location": "l", "venue": "v",
         "total_tickets": 10, "start_time": "2027-01-01T10:00:00",
         "end_time": "2027-01-01T12:00:00"}


def set_password(user_id, password="password123"):
    with SessionLocal() as db:
        user = db.get(User, user_id)
        user.password = UserService.get_password_hash(password)
        db.commit()
        return user.email


def login(client, email, password="password123"):
    return client.post("/api/v1/auth/token", data={"username": email, "password": password})


# --- input validation -------------------------------------------------------

def test_event_and_ticket_type_input_is_validated(make_sale, client, auth):
    sale = make_sale(stock=10)
    h = auth(sale.user.id)
    assert client.post("/api/v1/events/", headers=h, json={
        **EVENT, "end_time": EVENT["start_time"]}).status_code == 422
    assert client.post("/api/v1/events/", headers=h, json={
        **EVENT, "total_tickets": 0}).status_code == 422
    url = f"/api/v1/events/{sale.event_id}/ticket_types"
    for bad in ({"price": "-1", "total_tickets": 1}, {"price": "1", "total_tickets": 0},
                {"price": "1.001", "total_tickets": 1}):
        assert client.post(url, headers=h, json={"name": "x", "description": "",
                                                 **bad}).status_code == 422, bad


def test_ticket_types_cannot_exceed_event_capacity(make_sale, client, auth):
    sale = make_sale(stock=10)  # one ticket type already allocates all 10
    response = client.post(f"/api/v1/events/{sale.event_id}/ticket_types",
                           headers=auth(sale.user.id),
                           json={"name": "x", "description": "", "price": "5",
                                 "total_tickets": 1})
    assert response.status_code == 400 and "unallocated" in response.json()["detail"]


def test_changing_ticket_total_keeps_stock_consistent(make_sale, client, auth):
    from tests.test_correctness import reserve
    sale = make_sale(stock=10)
    h = auth(sale.user.id)
    url = f"/api/v1/events/{sale.event_id}/ticket_types/{sale.ticket_type_id}"
    reserve(sale), reserve(sale), reserve(sale)  # 3 held

    with SessionLocal() as db:
        db.execute(update(Event).values(total_tickets=20))
        db.commit()
    grown = client.patch(url, headers=h, json={"total_tickets": 15})
    assert grown.status_code == 200, grown.text
    assert grown.json()["remaining_tickets"] == 12  # used to stay at 7

    assert client.patch(url, headers=h, json={"total_tickets": 2}).status_code == 400
    shrunk = client.patch(url, headers=h, json={"total_tickets": 3})
    assert shrunk.json()["remaining_tickets"] == 0
    assert stock_state(sale) == (0, 3)


# --- rate limiting ------------------------------------------------------------

def test_login_locks_account_after_repeated_failures(make_sale, client):
    sale = make_sale(stock=1)
    email = set_password(sale.user.id)
    for _ in range(5):
        assert login(client, email, "wrong-password").status_code == 401
    locked = login(client, email)  # even the right password, until it expires
    assert locked.status_code == 429 and int(locked.headers["Retry-After"]) > 0


def test_successful_login_resets_failure_count(make_sale, client):
    sale = make_sale(stock=1)
    email = set_password(sale.user.id)
    for _ in range(4):
        login(client, email, "wrong-password")
    assert login(client, email).status_code == 200
    for _ in range(4):
        login(client, email, "wrong-password")
    assert login(client, email).status_code == 200


def test_reservations_are_rate_limited_per_user(make_sale, client, auth):
    sale = make_sale(stock=100)
    url = f"/api/v1/events/{sale.event_id}/reservations"
    body = {"ticket_quantity": 1, "ticket_type_id": str(sale.ticket_type_id)}
    codes = [client.post(url, json=body, headers={**auth(sale.user.id),
                                                  "Idempotency-Key": f"k{i}"}).status_code
             for i in range(31)]
    assert codes[:30] == [200] * 30 and codes[30] == 429
    other = make_sale(stock=1)  # a different user is unaffected
    assert client.post(f"/api/v1/events/{other.event_id}/reservations",
                       json={"ticket_quantity": 1, "ticket_type_id": str(other.ticket_type_id)},
                       headers={**auth(other.user.id), "Idempotency-Key": "x"}).status_code == 200


# --- token revocation -----------------------------------------------------------

def test_logout_everywhere_revokes_existing_tokens(make_sale, client):
    sale = make_sale(stock=1)
    email = set_password(sale.user.id)
    token = login(client, email).json()["access_token"]
    h = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/v1/account/users/profile", headers=h).status_code == 200
    assert client.post("/api/v1/auth/logout-all", headers=h).status_code == 204
    assert client.get("/api/v1/account/users/profile", headers=h).status_code == 401
    fresh = login(client, email).json()["access_token"]
    assert client.get("/api/v1/account/users/profile",
                      headers={"Authorization": f"Bearer {fresh}"}).status_code == 200


def test_password_change_requires_current_and_revokes_tokens(make_sale, client):
    sale = make_sale(stock=1)
    email = set_password(sale.user.id)
    h = {"Authorization": f"Bearer {login(client, email).json()['access_token']}"}
    url = "/api/v1/account/users/profile/password"
    assert client.post(url, headers=h, json={"current_password": "nope",
                                             "new_password": "newpassword1"}).status_code == 400
    assert client.post(url, headers=h, json={"current_password": "password123",
                                             "new_password": "newpassword1"}).status_code == 204
    assert client.get("/api/v1/account/users/profile", headers=h).status_code == 401
    assert login(client, email).status_code == 401
    assert login(client, email, "newpassword1").status_code == 200


def test_deactivated_user_cannot_log_in_or_use_tokens(make_sale, client, auth):
    sale = make_sale(stock=1)
    email = set_password(sale.user.id)
    with SessionLocal() as db:
        db.execute(update(User).where(User.id == sale.user.id).values(is_active=False))
        db.commit()
    assert login(client, email).status_code == 401
    assert client.get("/api/v1/account/users/profile",
                      headers=auth(sale.user.id)).status_code == 401


# --- production guard -----------------------------------------------------------

def test_production_refuses_unsafe_settings():
    base = settings.model_dump()
    with pytest.raises(ValueError, match="SECRET_KEY"):
        Settings(**{**base, "ENVIRONMENT": "production", "SECRET_KEY": "short",
                    "ALLOW_FAKE_PAYMENTS": True})
    with pytest.raises(ValueError, match="gives tickets away"):
        Settings(**{**base, "ENVIRONMENT": "production", "SECRET_KEY": "x" * 64})
    with pytest.raises(ValueError, match="FRONTEND_URL"):
        Settings(**{**base, "ENVIRONMENT": "production", "SECRET_KEY": "x" * 64,
                    "ALLOW_FAKE_PAYMENTS": True})
    Settings(**{**base, "ENVIRONMENT": "production", "SECRET_KEY": "x" * 64,
                "ALLOW_FAKE_PAYMENTS": True, "FRONTEND_URL": "https://tickets.example.com"})


# --- health, metrics, pagination -------------------------------------------------

def test_health_and_metrics(make_sale, client, monkeypatch):
    from tests.test_correctness import reserve
    assert client.get("/health/live").json() == {"status": "ok"}
    assert client.get("/health/ready").status_code == 200
    reserve(make_sale(stock=1))
    body = client.get("/metrics").text
    assert 'tickets_reserved_total{strategy="db_lock"}' in body
    assert 'route="/health/ready"' in body
    sale = make_sale(stock=1)
    client.get(f"/api/v1/events/{sale.event_id}")
    client.get("/no/such/path/123")
    body = client.get("/metrics").text
    # Full template with prefix and parameter names, never raw ids or 404 paths.
    assert 'route="/api/v1/events/{event_id}"' in body
    assert str(sale.event_id) not in body and "/no/such" not in body
    assert 'route="unmatched",status="404"' in body

    def down(*a, **k):
        raise RedisConnectionError("down")
    monkeypatch.setattr(redis_client, "ping", down)
    ready = client.get("/health/ready")
    assert ready.status_code == 503 and ready.json()["checks"]["redis"].startswith("error")


def test_events_are_paginated_searchable_and_upcoming_only(make_sale, client):
    sales = [make_sale(stock=1) for _ in range(5)]
    with SessionLocal() as db:
        db.execute(update(Event).where(Event.id == sales[0].event_id)
                   .values(name="Jazz 100% Live", end_time=datetime(2027, 1, 1, 12)))
        db.execute(update(Event).where(Event.id == sales[1].event_id)
                   .values(end_time=datetime(2020, 1, 1), start_time=datetime(2019, 12, 31)))
        db.commit()
    page1 = client.get("/api/v1/events/?limit=2").json()
    page2 = client.get("/api/v1/events/?limit=2&offset=2").json()
    assert len(page1) == 2 and len(page2) == 2
    assert not {e["id"] for e in page1} & {e["id"] for e in page2}
    all_ids = {e["id"] for e in client.get("/api/v1/events/").json()}
    assert str(sales[1].event_id) not in all_ids  # past event hidden
    assert [e["name"] for e in client.get("/api/v1/events/?q=100%25").json()] == ["Jazz 100% Live"]
    assert client.get("/api/v1/events/?q=%25%25%25").json() == []  # % is literal
    assert client.get("/api/v1/events/?limit=101").status_code == 422


# --- Redis outage ------------------------------------------------------------------

@pytest.fixture
def redis_down(monkeypatch):
    def fail(*args, **kwargs):
        raise RedisConnectionError("simulated outage")
    monkeypatch.setattr(redis_client, "execute_command", fail)


def test_reads_and_logins_survive_redis_outage(make_sale, client, redis_down):
    sale = make_sale(stock=1)
    email = set_password(sale.user.id)
    assert client.get("/api/v1/events/").status_code == 200          # cache bypassed
    assert client.get(f"/api/v1/events/{sale.event_id}").status_code == 200
    assert login(client, email).status_code == 200                   # limiter fails open


def test_redis_atomic_falls_back_to_row_lock_when_redis_is_down(
    make_sale, redis_down, monkeypatch
):
    from concurrent.futures import ThreadPoolExecutor

    from src.core.exceptions import NoEnoughTicketException
    from tests.test_correctness import reserve
    monkeypatch.setattr(settings, "STOCK_STRATEGY", "redis_atomic")
    sale = make_sale(stock=5)

    def attempt(_):
        try:
            reserve(sale)
            return True
        except NoEnoughTicketException:
            return False

    with ThreadPoolExecutor(10) as pool:
        assert sum(pool.map(attempt, range(10))) == 5
    assert stock_state(sale) == (0, 5)  # still no overselling


def test_idempotent_writes_fail_closed_with_503(make_sale, client, auth, redis_down):
    sale = make_sale(stock=1)
    response = client.post(
        f"/api/v1/events/{sale.event_id}/reservations",
        json={"ticket_quantity": 1, "ticket_type_id": str(sale.ticket_type_id)},
        headers={**auth(sale.user.id), "Idempotency-Key": "k"})
    assert response.status_code == 503 and response.headers["Retry-After"]
    assert stock_state(sale) == (1, 0)  # nothing happened


def test_lists_are_paged_and_load_relations_in_bulk(make_sale, client, auth):
    from sqlalchemy import event as sa_event

    from src.core.db import engine
    from tests.test_correctness import reserve
    sale = make_sale(stock=30)
    for _ in range(25):
        reserve(sale)
    url = f"/api/v1/events/{sale.event_id}/reservations"
    h = auth(sale.user.id)
    assert len(client.get(url, headers=h).json()) == 25
    first, second = (client.get(f"{url}?limit=10&offset={o}", headers=h).json() for o in (0, 10))
    assert len(first) == 10 and not {r["id"] for r in first} & {r["id"] for r in second}
    assert client.get(f"{url}?limit=201", headers=h).status_code == 422
    assert len(client.get("/api/v1/reservations/me?limit=5", headers=h).json()) == 5

    statements = []
    listener = lambda *args: statements.append(args[2])  # noqa: E731
    sa_event.listen(engine, "before_cursor_execute", listener)
    try:
        client.get(url, headers=h)
    finally:
        sa_event.remove(engine, "before_cursor_execute", listener)
    # 25 bookings must not mean 25+ queries (no N+1): auth, ownership check,
    # the page, and one bulk load per relationship.
    assert len(statements) <= 10, len(statements)


def test_search_tolerates_typos_and_ranks_best_match_first(make_sale, client):
    from src.event.models.event import Event
    names = {"Jazz Concert": "Blue Note", "Jazz Brunch": "Cafe", "Rock Night": "Arena"}
    sales = [make_sale(stock=1) for _ in names]
    with SessionLocal() as db:
        for sale, (name, venue) in zip(sales, names.items(), strict=True):
            db.execute(update(Event).where(Event.id == sale.event_id)
                       .values(name=name, venue=venue, location="Pune"))
        db.commit()
    found = [e["name"] for e in client.get("/api/v1/events/?q=jaz concrt").json()]
    assert found[0] == "Jazz Concert" and "Rock Night" not in found
    assert [e["name"] for e in client.get("/api/v1/events/?q=puen").json()]  # city typo
    assert client.get("/api/v1/events/?q=xylophone").json() == []
