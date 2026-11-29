"""Prometheus metrics, served at /metrics (internal only: Caddy doesn't route
it). With several uvicorn workers each process keeps its own counters, so
production sets PROMETHEUS_MULTIPROC_DIR and /metrics aggregates the files
all workers write there.

Route labels use the route template (/events/{event_id}), never the raw
path, so label cardinality stays bounded no matter how many events exist.
"""
import os

from prometheus_client import (
    REGISTRY,
    CollectorRegistry,
    Counter,
    Histogram,
    generate_latest,
    multiprocess,
)

HTTP_REQUESTS = Counter(
    "http_requests_total", "HTTP requests", ["method", "route", "status"])
HTTP_LATENCY = Histogram(
    "http_request_duration_seconds", "HTTP request latency", ["method", "route"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10))

TICKETS_RESERVED = Counter(
    "tickets_reserved_total", "Tickets reserved", ["strategy"])
SOLD_OUT = Counter(
    "reservations_sold_out_total", "Reservations rejected for lack of stock", ["strategy"])
PAYMENTS = Counter(
    "payments_total", "Payment outcomes", ["provider", "outcome"])
CHECKINS = Counter(
    "checkins_total", "Door check-ins", ["outcome"])
RATE_LIMITED = Counter(
    "rate_limited_total", "Requests rejected by a rate limit", ["scope"])
OVERLOAD = Counter(
    "overload_rejections_total", "Requests refused fast because the server was saturated",
    ["reason"])
CIRCUIT_EVENTS = Counter(
    "circuit_breaker_events_total", "Circuit breaker opened/closed/rejected calls", ["circuit", "event"])
HTTP_CACHE = Counter(
    "http_conditional_responses_total", "Public GETs answered in full vs 304 Not Modified", ["result"])
RETENTION_DELETED = Counter(
    "retention_deleted_rows_total", "Rows removed by the nightly retention job", ["table"])
REDIS_DEGRADED = Counter(
    "redis_degraded_total", "Times a component fell back because Redis failed", ["component"])


def render() -> bytes:
    if os.environ.get("PROMETHEUS_MULTIPROC_DIR"):
        registry = CollectorRegistry()
        multiprocess.MultiProcessCollector(registry)
        return generate_latest(registry)
    return generate_latest(REGISTRY)
AUTH_EVENTS = Counter(
    "auth_events_total", "Sign-ins, refreshes, resets and detected token reuse", ["event"])
