from typing import Literal
from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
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

    EMAILS_ENABLED: bool = True

    # Empty bucket disables event image uploads. Credentials come from the
    # EC2 instance role, never from settings.
    AWS_S3_BUCKET: str = ""
    AWS_REGION: str = "ap-south-1"

    IDEMPOTENCY_KEY_TTL_SECONDS: int = 24 * 60 * 60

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
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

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
