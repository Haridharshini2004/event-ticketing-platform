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
    pool_pre_ping=True,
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
