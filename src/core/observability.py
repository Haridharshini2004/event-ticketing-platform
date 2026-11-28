"""Error tracking (Sentry). Off unless SENTRY_DSN is set.

Unhandled exceptions in the API and in Celery tasks are reported with their
stack trace, request route and request id, grouped, and alerted on, instead
of being one log line among millions.

Privacy: request bodies are never captured, sentry-sdk 3 collects no PII by
default, and before_send strips anything that could still carry a credential
(Authorization and Cookie headers, cookies, query strings) before an event
leaves the server.
"""
import sentry_sdk

from src.core.config import settings
from src.core.middleware import get_request_id

SCRUBBED_HEADERS = {"authorization", "cookie", "set-cookie", "x-razorpay-signature", "idempotency-key"}


def scrub(event: dict, _hint: dict | None = None) -> dict:
    # Stack-frame locals hold raw request objects (headers with Bearer tokens
    # and cookies); sentry-sdk 3 has no switch to stop capturing them, so they
    # are dropped here. File/line/function context is kept.
    for exc in (event.get("exception") or {}).get("values") or []:
        for frame in (exc.get("stacktrace") or {}).get("frames") or []:
            frame.pop("vars", None)
    request = event.get("request") or {}
    headers = request.get("headers")
    if isinstance(headers, dict):
        request["headers"] = {k: ("[scrubbed]" if k.lower() in SCRUBBED_HEADERS else v)
                              for k, v in headers.items()}
    # Bodies can hold passwords (login, sign-up, reset); query strings tokens.
    for key in ("cookies", "data", "query_string"):
        if key in request:
            request[key] = "[scrubbed]"
    tags = event.setdefault("tags", {})
    if get_request_id() != "-":  # set in middleware; covers non-request code paths too
        tags.setdefault("request_id", get_request_id())
    return event


def init_error_tracking() -> bool:
    if not settings.SENTRY_DSN:
        return False
    sentry_sdk.init(
        dsn=settings.SENTRY_DSN,
        environment=settings.ENVIRONMENT,
        release=settings.GIT_SHA,
        # Never capture request bodies (logins, sign-ups and resets carry
        # passwords). sentry-sdk 3 collects no PII by default; scrub() below
        # is defence in depth for headers, cookies and query strings.
        max_request_body_size="never",
        traces_sample_rate=settings.SENTRY_TRACES_SAMPLE_RATE,
        before_send=scrub,
    )
    return True
