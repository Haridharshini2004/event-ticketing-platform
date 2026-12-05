"""Event times are the venue's wall-clock time plus an IANA time zone. They
are turned into UTC only to compare them with "now".

Zone names are checked against Postgres, which does the conversion in
queries: a name it doesn't know would break every query that touches the row.
"""
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import text

from src.core.db import DbSession
from src.core.exceptions import BadRequestException

# Old names that browsers still report and some Postgres images don't ship.
ALIASES = {
    "Asia/Calcutta": "Asia/Kolkata",
    "Asia/Katmandu": "Asia/Kathmandu",
    "Asia/Rangoon": "Asia/Yangon",
    "Asia/Saigon": "Asia/Ho_Chi_Minh",
    "Europe/Kiev": "Europe/Kyiv",
    "America/Buenos_Aires": "America/Argentina/Buenos_Aires",
}


def now_utc() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def resolve(db: DbSession, name: str) -> str:
    """The name to store, or a 400 if the database doesn't know it."""
    name = ALIASES.get(name, name)
    if not db.scalar(text("SELECT 1 FROM pg_timezone_names WHERE name = :n"), {"n": name}):
        raise BadRequestException(f"Unknown time zone: {name}. Use a name like Asia/Kolkata.")
    return name


def to_utc(local: datetime, zone: str) -> datetime:
    return local.replace(tzinfo=ZoneInfo(zone)).astimezone(UTC).replace(tzinfo=None)


def to_local(value: datetime, zone: str) -> datetime:
    """Wall-clock time at the venue. Naive input already is that."""
    if not value.tzinfo:
        return value
    return value.astimezone(ZoneInfo(zone)).replace(tzinfo=None)
