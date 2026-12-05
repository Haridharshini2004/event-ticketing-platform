from typing import Literal

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # production turns on the startup checks in _production_is_safe.
    ENVIRONMENT: Literal["development", "production"] = "development"
    # Demo deployments only: lets production run without a payment gateway.
    ALLOW_FAKE_PAYMENTS: bool = False

    SECRET_KEY: str
    ALGORITHM: str
    ACCESS_TOKEN_EXPIRE_MINUTES: int
    DB_HOST: str
    DB_PORT: int
    DB_NAME: str
    DB_USER: str
    DB_PASS: str

    PGADMIN_DEFAULT_EMAIL: str
    PGADMIN_DEFAULT_PASSWORD: str

    MAIL_USERNAME: str
    MAIL_FROM: str
    MAIL_PASSWORD: SecretStr
    MAIL_PORT: int
    MAIL_SERVER: str
    MAIL_FROM_NAME: str
    MAIL_STARTTLS: bool
    MAIL_SSL_TLS: bool
    USE_CREDENTIALS: bool
    VALIDATE_CERTS: bool

    UID: int
    GID: int

    # Redis is DB 0 (cache/stock counters/idempotency), Celery gets its own DBs
    # so a slow result backend can never interfere with app-level cache keys.
    REDIS_URL: str = "redis://redis:6379/0"
    CELERY_BROKER_URL: str = "redis://redis:6379/1"
    CELERY_RESULT_BACKEND: str = "redis://redis:6379/2"

    # db_lock (default): the existing SELECT ... FOR UPDATE path — no
    # behavior change unless this is switched. redis_atomic: an atomic
    # Lua check-and-decrement in Redis rejects overselling before the DB
    # is touched at all; lower latency under load, at the cost of needing
    # the reconciliation beat task (src/event/tasks.py) to catch drift.
    STOCK_STRATEGY: Literal["db_lock", "redis_atomic"] = "db_lock"

    WAITING_QUEUE_ADMIT_BATCH_SIZE: int = 50
    WAITING_QUEUE_ADMISSION_TTL_SECONDS: int = 600

    # Only for local testing; see src/webhook/security.py.
    WEBHOOK_ALLOW_PRIVATE_TARGETS: bool = False

    # Per process. Keep (workers x (size + overflow)) under Postgres's
    # max_connections.
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 10
    # Fail fast instead of queueing forever (all return 503 Retry-After):
    DB_POOL_TIMEOUT_SECONDS: int = 5         # waiting for a free connection
    DB_LOCK_TIMEOUT_MS: int = 5000           # waiting for a row lock (hot ticket type)
    DB_STATEMENT_TIMEOUT_MS: int = 10000     # any single query
    DB_IDLE_IN_TRANSACTION_TIMEOUT_MS: int = 30000  # a stuck request can't hold locks forever
    # Per API worker; beyond this, new requests are shed with 503 at once.
    MAX_IN_FLIGHT_REQUESTS: int = 200

    EMAILS_ENABLED: bool = True

    # Empty bucket disables event image uploads. Credentials come from the
    # EC2 instance role, never from settings.
    AWS_S3_BUCKET: str = ""
    AWS_REGION: str = "ap-south-1"
    # Error tracking; empty disables it. GIT_SHA tags events with the release.
    SENTRY_DSN: str = ""
    SENTRY_TRACES_SAMPLE_RATE: float = 0.0
    GIT_SHA: str = "dev"
    # Distributed tracing; empty endpoint disables it (e.g. http://jaeger:4318).
    OTEL_EXPORTER_OTLP_ENDPOINT: str = ""
    OTEL_TRACES_SAMPLE_RATE: float = 1.0

    # Used instead of S3 when AWS_S3_BUCKET is empty.
    MEDIA_DIR: str = "media"

    IDEMPOTENCY_KEY_TTL_SECONDS: int = 24 * 60 * 60

    # Nightly retention job (src/core/retention.py).
    AUDIT_RETENTION_DAYS: int = 365
    WEBHOOK_LOG_RETENTION_DAYS: int = 90

    RATE_LIMIT_ENABLED: bool = True
    # Reject passwords found in known breaches (Have I Been Pwned). Only the
    # first 5 characters of the password's SHA-1 hash leave the server.
    PASSWORD_BREACH_CHECK_ENABLED: bool = False
    # Kill switch for WebSocket availability updates (pages still work).
    LIVE_UPDATES_ENABLED: bool = True

    # Browser sessions: a short access token in memory plus a rotating
    # refresh token in an httpOnly cookie.
    REFRESH_TOKEN_DAYS: int = 14
    PASSWORD_RESET_MINUTES: int = 30

    # Buyers can cancel a paid booking for a full refund until this many
    # hours before the event starts. Organizer cancellations always refund.
    CANCELLATION_CUTOFF_HOURS: int = 24
    # Used to build links in emails (password reset).
    FRONTEND_URL: str = "http://localhost:5173"

    # fake: POST /reservations/{id}/payments completes instantly with no
    # gateway (dev, tests, load tests). razorpay: real orders, checkout and
    # signed webhooks; the fake endpoint is then refused.
    PAYMENT_PROVIDER: Literal["fake", "razorpay"] = "fake"
    PAYMENT_CURRENCY: str = "INR"
    RAZORPAY_KEY_ID: str = ""
    RAZORPAY_KEY_SECRET: SecretStr = SecretStr("")
    RAZORPAY_WEBHOOK_SECRET: SecretStr = SecretStr("")
    RAZORPAY_API_URL: str = "https://api.razorpay.com/v1"

    # "ignore": .env also carries variables meant for compose, not the app.
    # hide_input_in_errors: a failed check must never print secrets into logs.
    model_config = SettingsConfigDict(
        env_file=".env", extra="ignore", hide_input_in_errors=True)

    @model_validator(mode="after")
    def _production_is_safe(self) -> "Settings":
        """Refuse to start in production with settings that are fine for a
        laptop but dangerous on the internet. Failing at boot is far better
        than discovering it from an incident."""
        if self.ENVIRONMENT != "production":
            return self
        problems = []
        if len(self.SECRET_KEY) < 32 or "change-me" in self.SECRET_KEY:
            problems.append("SECRET_KEY must be at least 32 random characters "
                            "(openssl rand -hex 32)")
        if self.WEBHOOK_ALLOW_PRIVATE_TARGETS:
            problems.append("WEBHOOK_ALLOW_PRIVATE_TARGETS must be false (SSRF)")
        if self.PAYMENT_PROVIDER == "fake" and not self.ALLOW_FAKE_PAYMENTS:
            problems.append("PAYMENT_PROVIDER=fake gives tickets away; use razorpay "
                            "or set ALLOW_FAKE_PAYMENTS=true for a demo")
        if not self.RATE_LIMIT_ENABLED:
            problems.append("RATE_LIMIT_ENABLED must be true")
        if not self.FRONTEND_URL.startswith("https://"):
            problems.append("FRONTEND_URL must be https:// (reset links carry tokens)")
        if problems:
            raise ValueError("Unsafe production settings: " + "; ".join(problems))
        return self

    @model_validator(mode="after")
    def _razorpay_needs_keys(self) -> "Settings":
        if self.PAYMENT_PROVIDER == "razorpay" and not (
            self.RAZORPAY_KEY_ID
            and self.RAZORPAY_KEY_SECRET.get_secret_value()
            and self.RAZORPAY_WEBHOOK_SECRET.get_secret_value()
        ):
            raise ValueError(
                "PAYMENT_PROVIDER=razorpay needs RAZORPAY_KEY_ID, "
                "RAZORPAY_KEY_SECRET and RAZORPAY_WEBHOOK_SECRET.")
        return self


settings = Settings()  # type: ignore
