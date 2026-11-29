"""Distributed tracing with OpenTelemetry. Off unless
OTEL_EXPORTER_OTLP_ENDPOINT is set (compose.monitoring.yaml sets it and
runs Jaeger).

One booking becomes one trace: the HTTP request, every SQL statement (with
how long each lock wait took), every Redis call, the outbound Razorpay or
webhook HTTP call, and the Celery tasks it enqueues (context travels in the
task headers). Log lines carry the trace_id, so you can jump from a slow
trace to its logs and back.
"""
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter
from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased

from src.core.config import settings

_initialized = False


def init_tracing(service: str, app=None, exporter: SpanExporter | None = None) -> bool:
    """Call once per process (API: with the FastAPI app; worker: without)."""
    global _initialized
    if _initialized or not (exporter or settings.OTEL_EXPORTER_OTLP_ENDPOINT):
        return _initialized
    if exporter is None:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        exporter = OTLPSpanExporter(endpoint=f"{settings.OTEL_EXPORTER_OTLP_ENDPOINT.rstrip('/')}/v1/traces")

    provider = TracerProvider(
        resource=Resource.create({"service.name": service, "service.version": settings.GIT_SHA,
                                  "deployment.environment": settings.ENVIRONMENT}),
        # Follow the caller's decision when there is one; otherwise sample a
        # fraction of new traces (1.0 in dev, lower under production load).
        sampler=ParentBased(TraceIdRatioBased(settings.OTEL_TRACES_SAMPLE_RATE)))
    provider.add_span_processor(BatchSpanProcessor(exporter))
    trace.set_tracer_provider(provider)

    from opentelemetry.instrumentation.celery import CeleryInstrumentor
    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
    from opentelemetry.instrumentation.redis import RedisInstrumentor
    from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor

    from src.core.db import engine
    SQLAlchemyInstrumentor().instrument(engine=engine)
    RedisInstrumentor().instrument()
    HTTPXClientInstrumentor().instrument()
    CeleryInstrumentor().instrument()
    if app is not None:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        FastAPIInstrumentor.instrument_app(app, excluded_urls="health,metrics")
    _initialized = True
    return True


def current_trace_id() -> str | None:
    context = trace.get_current_span().get_span_context()
    return format(context.trace_id, "032x") if context.is_valid else None
