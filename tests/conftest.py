"""Tests need real Postgres and Redis (row locks and Lua scripts are the
things under test). They use their own database and Redis DB:

    docker compose exec api pytest
"""
import os
import uuid
from datetime import datetime
from types import SimpleNamespace

# Must be set before anything under src/ reads settings.
os.environ["DB_NAME"] = "event_ticketing_test"
# Short lock timeout so the overload tests run fast.
os.environ["DB_LOCK_TIMEOUT_MS"] = "1500"
# Independent of how the container was started: tracing off (test_tracing
# turns it on in a subprocess), and no background live-update timers firing
# into the next test's freshly dropped tables (test_live enables them).
os.environ["OTEL_EXPORTER_OTLP_ENDPOINT"] = ""
os.environ["LIVE_UPDATES_ENABLED"] = "false"
# Never reach a real mail server, whatever the developer's .env says.
os.environ["EMAILS_ENABLED"] = "false"
os.environ["PASSWORD_BREACH_CHECK_ENABLED"] = "false"  # no outside calls
os.environ["REDIS_URL"] = os.environ.get("TEST_REDIS_URL", "redis://redis:6379/15")

import pytest
from sqlalchemy import create_engine, text

from src.core.config import settings

_admin = create_engine(
    f"postgresql://{settings.DB_USER}:{settings.DB_PASS}@{settings.DB_HOST}/postgres",
    isolation_level="AUTOCOMMIT",
)
with _admin.connect() as conn:
    if not conn.scalar(text("SELECT 1 FROM pg_database WHERE datname = :n"),
                       {"n": settings.DB_NAME}):
        conn.execute(text(f"CREATE DATABASE {settings.DB_NAME}"))

import src.audit.models  # noqa: E402,F401
import src.auth.models  # noqa: E402,F401
import src.event.models.reservation  # noqa: E402,F401
import src.ledger.models  # noqa: E402,F401
import src.payment.models  # noqa: E402,F401
import src.promo.models  # noqa: E402,F401
import src.waitlist.models  # noqa: E402,F401
import src.webhook.models  # noqa: E402,F401
from src.account.models import Role, User  # noqa: E402
from src.auth.services import AuthService  # noqa: E402
from src.core.db import SessionLocal, engine  # noqa: E402
from src.core.models import Base, DataLookup  # noqa: E402
from src.core.redis import redis_client  # noqa: E402
from src.event.models.event import Event  # noqa: E402
from src.event.schemas.ticket import TicketTypeSchema  # noqa: E402
from src.event.services.ticket_type import TicketTypeService  # noqa: E402

LOOKUPS = [
    ("reservation_status", "reservation_status_confirmed"),
    ("reservation_status", "reservation_status_canceled"),
    ("reservation_status", "reservation_status_completed"),
    ("ticket_status", "ticket_status_active"),
    ("ticket_status", "ticket_status_sold"),
    ("reservation_status", "reservation_status_refunded"),
    ("transaction_payment_status_type", "transaction_payment_status_completed"),
    ("transaction_payment_status_type", "transaction_payment_status_refunded"),
]


# Tables come from the models, not migrations, so install the extensions the
# migrations would (pg_trgm powers typo-tolerant search).
with engine.begin() as conn:
    conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))


@pytest.fixture(autouse=True)
def clean_state():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    redis_client.flushdb()
    with SessionLocal() as db:
        db.add_all(DataLookup(type=t, value=v, name=v, description="", remark="")
                   for t, v in LOOKUPS)
        db.commit()
    yield


@pytest.fixture
def make_sale():
    """Creates an organizer, an event, and one ticket type with `stock` seats."""
    def _make(stock: int) -> SimpleNamespace:
        with SessionLocal() as db:
            role = Role(name="r", code="R")
            db.add(role)
            db.flush()
            suffix = uuid.uuid4().hex[:6]
            user = User(username=f"u{suffix}", email=f"{suffix}@example.com",
                        role_id=role.id, password="x",
                        email_verified_at=datetime.utcnow())
            db.add(user)
            db.flush()
            event = Event(name="e", organizer_id=user.id, description="d",
                          location="l", venue="v", total_tickets=stock,
                          start_time="2027-01-01T10:00:00",
                          end_time="2027-01-01T12:00:00")
            db.add(event)
            db.commit()
            ticket_type = TicketTypeService.create_ticket_types(
                db, event.id, TicketTypeSchema(
                    name="GA", description="d", price=10, total_tickets=stock))
            return SimpleNamespace(
                user=SimpleNamespace(id=user.id), event_id=event.id,
                ticket_type_id=ticket_type.id)
    return _make


@pytest.fixture
def client():
    from fastapi.testclient import TestClient

    from src.main import app
    return TestClient(app)


@pytest.fixture
def auth():
    """Authorization headers for a user id."""
    def _headers(user_id):
        token = AuthService.create_access_token(user_id)
        return {"Authorization": f"Bearer {token}"}
    return _headers
