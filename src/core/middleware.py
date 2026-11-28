import logging
import time
import uuid
from contextvars import ContextVar
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from src.core.metrics import HTTP_LATENCY, HTTP_REQUESTS

REQUEST_ID_HEADER = "X-Request-ID"
access_logger = logging.getLogger("access")

# Carries the correlation id across the request's call stack (and, via Celery
# task headers, into the background task that a request enqueues) so every
# log line emitted while handling it can be tied back together.
request_id_ctx_var: ContextVar[str] = ContextVar("request_id", default="-")


def get_request_id() -> str:
    return request_id_ctx_var.get()


class CorrelationIdMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        request_id = (request.headers.get(REQUEST_ID_HEADER) or str(uuid.uuid4()))[:64]
        token = request_id_ctx_var.set(request_id)
        started = time.perf_counter()
        try:
            response = await call_next(request)
            elapsed = time.perf_counter() - started
            access_logger.info(
                f"{request.method} {request.url.path} {response.status_code} "
                f"{elapsed * 1000:.1f}ms")
            # Template, not raw path: bounded label cardinality.
            route = getattr(request.scope.get("route"), "path", "unmatched")
            if route != "/metrics":
                HTTP_REQUESTS.labels(request.method, route, response.status_code).inc()
                HTTP_LATENCY.labels(request.method, route).observe(elapsed)
        finally:
            request_id_ctx_var.reset(token)

        response.headers[REQUEST_ID_HEADER] = request_id
        return response
