"""Sentry: crashes are reported, and credentials never leave the server."""
import pytest
import sentry_sdk
from fastapi.testclient import TestClient
from sentry_sdk.transport import Transport

from src.core import observability
from src.core.config import settings


class CapturingTransport(Transport):
    def __init__(self, options=None):
        super().__init__(options)
        self.events = []

    def capture_envelope(self, envelope):
        self.events += [item.payload.json for item in envelope.items if item.type == "event"]


@pytest.fixture
def sentry(monkeypatch):
    transport = CapturingTransport()
    monkeypatch.setattr(settings, "SENTRY_DSN", "https://public@o0.ingest.sentry.io/0")
    original = sentry_sdk.init

    def init_with_capture(**kwargs):
        return original(transport=transport, **kwargs)
    monkeypatch.setattr(observability.sentry_sdk, "init", init_with_capture)
    assert observability.init_error_tracking()
    yield transport
    sentry_sdk.get_client().close()
    original(dsn=None)  # back to a disabled client for other tests


def test_unhandled_crash_is_reported_without_credentials(sentry, make_sale, auth, monkeypatch):
    from src.event.services.event import EventService
    from src.main import app

    def crash(*args, **kwargs):
        raise RuntimeError("database exploded")
    monkeypatch.setattr(EventService, "get_organizer_events", staticmethod(crash))
    sale = make_sale(stock=1)
    client = TestClient(app, raise_server_exceptions=False)
    response = client.get("/api/v1/events/mine?token=secret-in-query",
                          headers={**auth(sale.user.id), "Cookie": "tf_refresh=secret-cookie",
                                   "X-Request-ID": "req-abc"})
    assert response.status_code == 500
    sentry_sdk.flush()

    event = next(e for e in sentry.events
                 if e.get("exception", {}).get("values", [{}])[-1].get("value") == "database exploded")
    assert event["tags"]["request_id"] == "req-abc"
    # Not in headers, cookies, query string, nor stack-frame local variables
    # (where raw ASGI request objects carry them).
    # Source lines Sentry attaches to frames are code (this test's own source
    # contains the literals), not request data, so leave them out of the check.
    import copy
    data = copy.deepcopy(event)
    for exc in data["exception"]["values"]:
        for frame in exc.get("stacktrace", {}).get("frames", []):
            for key in ("pre_context", "context_line", "post_context"):
                frame.pop(key, None)
    blob = str(data)
    for secret in ("Bearer ", "secret-cookie", "secret-in-query"):
        assert secret not in blob, secret
    assert event["exception"]["values"][-1]["stacktrace"]["frames"]  # trace still useful


def test_internal_invariant_errors_are_reported(sentry, make_sale, auth, monkeypatch):
    from src.core.exceptions import InternalInvariantError
    from src.event.services.event import EventService
    from src.main import app

    def broken(*args, **kwargs):
        raise InternalInvariantError("lookup row missing")
    monkeypatch.setattr(EventService, "get_organizer_events", staticmethod(broken))
    sale = make_sale(stock=1)
    response = TestClient(app).get("/api/v1/events/mine", headers=auth(sale.user.id))
    assert response.status_code == 500 and response.json() == {"detail": "Internal server error."}
    sentry_sdk.flush()
    assert any("lookup row missing" in str(e) for e in sentry.events)


def test_disabled_without_dsn(monkeypatch):
    monkeypatch.setattr(settings, "SENTRY_DSN", "")
    assert observability.init_error_tracking() is False
