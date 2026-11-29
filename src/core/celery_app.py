from celery import Celery
from celery.schedules import crontab
from celery.signals import before_task_publish, task_prerun, worker_process_init

import src.core.logger  # noqa: F401 — configures JSON logging before any task runs
from src.core.config import settings
from src.core.middleware import get_request_id, request_id_ctx_var

celery_app = Celery(
    "event_ticketing",
    broker=settings.CELERY_BROKER_URL,
    backend=settings.CELERY_RESULT_BACKEND,
)
# Celery tracks the "current app" per thread. FastAPI runs sync endpoints in
# a thread pool, where shared_task would otherwise resolve to an unconfigured
# fallback app and every .delay() from a request would fail (refunds and
# webhooks then only went out via the periodic sweeps). Make this app the
# process-wide default.
celery_app.set_default()

# Task failures go to Sentry too (no-op without SENTRY_DSN).
from src.core.observability import init_error_tracking  # noqa: E402

init_error_tracking()


@worker_process_init.connect
def _start_tracing(**_kwargs) -> None:
    # After the worker forks: span exporters don't survive a fork.
    from src.core.tracing import init_tracing
    init_tracing("ticketing-worker")

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    broker_connection_retry_on_startup=True,
    # Keep our JSON/correlation-id logging config (src/core/logger.py) instead
    # of letting Celery replace the root logger with its own plain formatter.
    worker_hijack_root_logger=False,
)

# Picked up by phase 1-3 task modules (webhook delivery, waiting-queue
# admission, idempotency-key cleanup) as they're added.
celery_app.autodiscover_tasks(["src.webhook", "src.event", "src.core", "src.waitlist"])

celery_app.conf.beat_schedule = {
    "reconcile-stock-counters": {
        "task": "event.reconcile_stock_counters",
        "schedule": 30.0,
    },
    "admit-from-waiting-queues": {
        "task": "event.admit_from_waiting_queues",
        "schedule": 5.0,
    },
    "sweep-webhook-deliveries": {
        "task": "webhook.sweep",
        "schedule": 60.0,
    },
    "release-expired-reservations": {
        "task": "event.release_expired_reservations",
        "schedule": 60.0,
    },
    "purge-expired-data": {
        "task": "core.purge_expired_data",
        "schedule": crontab(hour=3, minute=17),  # nightly, off the hour
    },
    "send-event-reminders": {
        "task": "event.send_reminders",
        "schedule": 900.0,
    },
    "finish-event-cancellations": {
        "task": "event.finish_event_cancellations",
        "schedule": 120.0,
    },
}


@before_task_publish.connect
def _attach_request_id(headers: dict | None = None, **_kwargs) -> None:
    """Stamps the enqueuing request's correlation id onto the task message
    so the worker can pick it back up in `_restore_request_id` below."""
    if headers is not None:
        headers["request_id"] = get_request_id()


@task_prerun.connect
def _restore_request_id(task=None, **_kwargs) -> None:
    request_id = getattr(task.request, "request_id", None) if task else None
    request_id_ctx_var.set(request_id or "-")
