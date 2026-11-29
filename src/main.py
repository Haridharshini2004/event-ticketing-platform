from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from src.account.router import router as account_router
from src.audit.routes import router as audit_router
from src.auth.routes import router as auth_router
from src.core.celery_app import celery_app  # noqa: F401
from src.core.config import settings
from src.core.exceptions import register_global_exceptions
from src.core.health import router as health_router
from src.core.middleware import CorrelationIdMiddleware, LoadSheddingMiddleware
from src.core.observability import init_error_tracking
from src.core.routes import router as core_router
from src.core.tracing import init_tracing
from src.event.live import router as live_router
from src.event.router import router as event_router
from src.ledger.routes import router as ledger_router
from src.payment.routes import router as payment_router
from src.promo.routes import router as promo_router
from src.waitlist.routes import router as waitlist_router
from src.webhook.routes import router as webhook_router

init_error_tracking()
app = FastAPI()
init_tracing("ticketing-api", app)  # no-op unless OTEL_EXPORTER_OTLP_ENDPOINT is set

app.add_middleware(CorrelationIdMiddleware)
# Added last = outermost: shed before doing any other work.
app.add_middleware(LoadSheddingMiddleware)

app.include_router(health_router)
app.include_router(core_router, prefix="/api/v1/core", tags=["Core"])
app.include_router(account_router, prefix="/api/v1/account")
app.include_router(event_router, prefix="/api/v1", tags=["Event"])
app.include_router(auth_router, prefix="/api/v1")
app.include_router(audit_router, prefix="/api/v1")
app.include_router(promo_router, prefix="/api/v1")
app.include_router(waitlist_router, prefix="/api/v1")
app.include_router(live_router, prefix="/api/v1")
app.include_router(ledger_router, prefix="/api/v1")
app.include_router(webhook_router, prefix="/api/v1")
app.include_router(payment_router, prefix="/api/v1")

register_global_exceptions(app)

if not settings.AWS_S3_BUCKET:
    # Local photo storage (dev / single-server demo). StaticFiles resolves
    # paths safely, so ../ can't escape the media directory.
    Path(settings.MEDIA_DIR).mkdir(parents=True, exist_ok=True)
    app.mount("/api/v1/media", StaticFiles(directory=settings.MEDIA_DIR), name="media")
