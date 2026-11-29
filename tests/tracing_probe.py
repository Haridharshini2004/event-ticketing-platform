"""Run in a fresh process by test_tracing.py (instrumentation is global and
must be installed before the app serves its first request)."""
import json
import sys

from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

import tests.conftest as conftest  # noqa: F401  (test DB and Redis settings)
from src.core.tracing import init_tracing
from src.main import app

exporter = InMemorySpanExporter()
assert init_tracing("ticketing-api", app, exporter=exporter)

from fastapi.testclient import TestClient  # noqa: E402

from src.auth.services import AuthService  # noqa: E402

event_id, ticket_type_id, user_id = sys.argv[1:4]
client = TestClient(app)
response = client.post(
    f"/api/v1/events/{event_id}/reservations",
    json={"ticket_quantity": 1, "ticket_type_id": ticket_type_id},
    headers={"Authorization": f"Bearer {AuthService.create_access_token(user_id)}",
             "Idempotency-Key": "trace-1"})
from opentelemetry import trace  # noqa: E402

trace.get_tracer_provider().force_flush()
spans = exporter.get_finished_spans()
print(json.dumps({
    "status": response.status_code,
    "spans": [{"name": s.name, "kind": s.kind.name, "trace": format(s.context.trace_id, "032x"),
               "attrs": {k: str(v) for k, v in (s.attributes or {}).items()}} for s in spans],
}))
