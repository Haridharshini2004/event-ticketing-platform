from collections.abc import Generator
from contextlib import contextmanager
from typing import Annotated, Any

from fastapi import Depends
from sqlalchemy import URL, Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from src.core.config import settings

DB_USER = settings.DB_USER
DB_PASS = settings.DB_PASS
DB_HOST = settings.DB_HOST
DB_NAME = settings.DB_NAME

# URL.create escapes the password; an f-string breaks on "@" or "/".
url = URL.create(
    "postgresql", username=DB_USER, password=DB_PASS, host=DB_HOST,
    port=settings.DB_PORT, database=DB_NAME,
)

engine: Engine = create_engine(
    url,
    pool_size=settings.DB_POOL_SIZE,
    max_overflow=settings.DB_MAX_OVERFLOW,
    pool_timeout=settings.DB_POOL_TIMEOUT_SECONDS,
    pool_pre_ping=True,
    # Server-side limits on every connection: under overload a request gives
    # up in seconds (and gets a 503) instead of queueing until everything
    # times out. See RUNBOOK "Slow bookings".
    connect_args={"options": " ".join([
        f"-c lock_timeout={settings.DB_LOCK_TIMEOUT_MS}",
        f"-c statement_timeout={settings.DB_STATEMENT_TIMEOUT_MS}",
        f"-c idle_in_transaction_session_timeout={settings.DB_IDLE_IN_TRANSACTION_TIMEOUT_MS}",
    ])},
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def get_db() -> Generator[Session, Any, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


DbSession = Annotated[Session, Depends(get_db)]


# A cutom manager for atomic transaction
@contextmanager
def atomic_transaction(db: DbSession):
    try:
        yield
        db.commit()
    except Exception:
        db.rollback()
        raise
