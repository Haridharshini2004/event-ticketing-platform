import logging
import os
import socket
import time
import uuid
from contextvars import ContextVar

import sentry_sdk
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from src.core.metrics import HTTP_LATENCY, HTTP_REQUESTS, OVERLOAD

REQUEST_ID_HEADER = "X-Request-ID"
INSTANCE_ID = f"{socket.gethostname()}:{os.getpid()}"
access_logger = logging.getLogger("access")

# Carries the correlation id across the request's call stack (and, via Celery
# task headers, into the background task that a request enqueues) so every
# log line emitted while handling it can be tied back together.
request_id_ctx_var: ContextVar[str] = ContextVar("request_id", default="-")


def get_request_id() -> str:
    return request_id_ctx_var.get()


def route_template(request: Request) -> str:
    """/api/v1/events/9f1c... -> /api/v1/events/{event_id}, so metric labels
    stay bounded however many events exist. Built from the real path and its
    path params rather than the matched route object, whose path is relative
    to its sub-router in recent FastAPI versions (the /api/v1 prefix is lost)."""
    if request.scope.get("route") is None:
        return "unmatched"  # 404s: never label by arbitrary client paths
    path = request.url.path
    for name, value in request.scope.get("path_params", {}).items():
        path = path.replace(f"/{value}", f"/{{{name}}}", 1)
    return path


class LoadSheddingMiddleware:
    """Caps concurrent requests per worker. When a worker is saturated, a
    fast 503 lets the client (or load balancer) retry elsewhere, instead of
    queueing work that will time out anyway and dragging everything down.
    Pure ASGI (not BaseHTTPMiddleware) so the check costs almost nothing.
    Health checks and metrics are never shed."""

    EXEMPT = ("/health/", "/metrics")

    def __init__(self, app):
        self.app = app
        self.in_flight = 0

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"].startswith(self.EXEMPT):
            return await self.app(scope, receive, send)
        from src.core.config import settings
        if self.in_flight >= settings.MAX_IN_FLIGHT_REQUESTS:
            OVERLOAD.labels(reason="in_flight").inc()
            response = JSONResponse({"detail": "We're very busy right now. Please retry in a moment."},
                                    status_code=503, headers={"Retry-After": "1"})
            return await response(scope, receive, send)
        self.in_flight += 1  # single event loop per worker: no lock needed
        try:
            await self.app(scope, receive, send)
        finally:
            self.in_flight -= 1


class CorrelationIdMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        request_id = (request.headers.get(REQUEST_ID_HEADER) or str(uuid.uuid4()))[:64]
        token = request_id_ctx_var.set(request_id)
        # For the audit log: who (network-wise) made this request.
        from src.audit.service import client_ip_var, user_agent_var
        client_ip_var.set(request.client.host if request.client else None)
        user_agent_var.set(request.headers.get("user-agent"))
        # Sentry reports a crash after this middleware has unwound, so put
        # the id on Sentry's per-request scope now (no-op without a DSN).
        sentry_sdk.set_tag("request_id", request_id)
        started = time.perf_counter()
        try:
            response = await call_next(request)
            elapsed = time.perf_counter() - started
            access_logger.info(
                f"{request.method} {request.url.path} {response.status_code} "
                f"{elapsed * 1000:.1f}ms")
            route = route_template(request)
            if route != "/metrics":
                HTTP_REQUESTS.labels(request.method, route, response.status_code).inc()
                HTTP_LATENCY.labels(request.method, route).observe(elapsed)
        finally:
            request_id_ctx_var.reset(token)

        response.headers[REQUEST_ID_HEADER] = request_id
        # Which instance answered: invaluable when debugging behind a load
        # balancer. (The production Caddy strips it from public responses.)
        response.headers["X-Served-By"] = INSTANCE_ID
        return response
