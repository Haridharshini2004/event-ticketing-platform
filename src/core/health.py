"""Health and metrics endpoints, mounted at the root (not under /api).

/health/live   the process is up; restart it if this fails.
/health/ready  it can serve traffic: Postgres and Redis both answer. A load
               balancer stops routing here (but doesn't restart) on 503.
/metrics       Prometheus. Not routed by Caddy, so only reachable from
               inside the Docker network.
"""
from fastapi import APIRouter, Response
from fastapi.responses import JSONResponse
from sqlalchemy import text

from src.core.db import SessionLocal
from src.core.metrics import render
from src.core.redis import redis_client

router = APIRouter(tags=["Health"])


@router.get("/health/live")
def live() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/health/ready")
def ready() -> JSONResponse:
    checks: dict[str, str] = {}
    try:
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
        checks["postgres"] = "ok"
    except Exception as e:  # noqa: BLE001 - report any failure
        checks["postgres"] = f"error: {type(e).__name__}"
    try:
        redis_client.ping()
        checks["redis"] = "ok"
    except Exception as e:  # noqa: BLE001
        checks["redis"] = f"error: {type(e).__name__}"
    healthy = all(v == "ok" for v in checks.values())
    return JSONResponse({"status": "ok" if healthy else "degraded", "checks": checks},
                        status_code=200 if healthy else 503)


@router.get("/metrics", include_in_schema=False)
def metrics() -> Response:
    return Response(render(), media_type="text/plain; version=0.0.4")
