"""One booking = one trace through HTTP, SQL and Redis."""
import json
import subprocess
import sys


def test_booking_produces_one_connected_trace(make_sale):
    sale = make_sale(stock=2)
    result = subprocess.run(
        [sys.executable, "-m", "tests.tracing_probe", str(sale.event_id),
         str(sale.ticket_type_id), str(sale.user.id)],
        capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr[-2000:]
    report = json.loads(result.stdout.strip().splitlines()[-1])
    assert report["status"] == 200
    spans = report["spans"]
    server = [s for s in spans if s["kind"] == "SERVER"]
    sql = [s for s in spans if "db.statement" in s["attrs"] or s["attrs"].get("db.system") == "postgresql"]
    redis = [s for s in spans if s["attrs"].get("db.system") == "redis"]
    assert server and sql and redis
    assert "/reservations" in server[0]["name"]
    # Every span of the request belongs to the same trace.
    assert len({s["trace"] for s in server + sql + redis}) == 1
    assert any("FOR NO KEY UPDATE" in s["attrs"].get("db.statement", "") for s in sql)


def test_tracing_is_off_without_an_endpoint():
    from src.core.tracing import _initialized, current_trace_id
    assert _initialized is False and current_trace_id() is None
