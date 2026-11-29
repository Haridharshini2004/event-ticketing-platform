"""Promo codes: percentage off, limited uses, optional expiry.

The use limit holds under any concurrency because a use is claimed with one
conditional statement, `UPDATE ... SET used_count = used_count + 1 WHERE
used_count < max_uses`, which Postgres serializes per row: of 1,000
simultaneous checkouts for the last use, exactly one updates a row. A CHECK
constraint backs it up. A use is given back when its hold expires or the
booking is cancelled, so abandoned checkouts don't burn the code.
"""
import uuid
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select, update

from src.core.db import DbSession
from src.core.exceptions import BadRequestException, IdempotencyConflictException
from src.promo.models import PromoCode


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def normalize(code: str) -> str:
    return code.strip().upper()


def discount_for(subtotal: Decimal, percent_off: int) -> Decimal:
    return (subtotal * percent_off / 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class PromoService:
    @staticmethod
    def create(db: DbSession, event_id: uuid.UUID, code: str, percent_off: int,
               max_uses: int, expires_at: datetime | None) -> PromoCode:
        code = normalize(code)
        if db.scalar(select(PromoCode.id).where(PromoCode.event_id == event_id, PromoCode.code == code)):
            raise IdempotencyConflictException(f"Code {code} already exists for this event.")
        promo = PromoCode(event_id=event_id, code=code, percent_off=percent_off,
                          max_uses=max_uses, expires_at=expires_at)
        db.add(promo)
        db.commit()
        return promo

    @staticmethod
    def find_valid(db: DbSession, event_id: uuid.UUID, code: str) -> PromoCode:
        promo = db.scalar(select(PromoCode).where(
            PromoCode.event_id == event_id, PromoCode.code == normalize(code)))
        if not promo:
            raise BadRequestException("That promo code isn't valid for this event.")
        if promo.expires_at and promo.expires_at <= _now():
            raise BadRequestException("That promo code has expired.")
        if promo.used_count >= promo.max_uses:
            raise BadRequestException("That promo code has been fully used.")
        return promo

    @staticmethod
    def claim(db: DbSession, event_id: uuid.UUID, code: str, subtotal: Decimal) -> tuple[uuid.UUID, Decimal]:
        """Takes one use inside the caller's transaction; returns
        (promo id, discount). Rolled back with the booking if it fails."""
        promo = PromoService.find_valid(db, event_id, code)
        claimed = db.execute(
            update(PromoCode)
            .where(PromoCode.id == promo.id, PromoCode.used_count < PromoCode.max_uses)
            .values(used_count=PromoCode.used_count + 1))
        if claimed.rowcount != 1:  # someone took the last use a moment ago
            raise BadRequestException("That promo code has been fully used.")
        return promo.id, discount_for(subtotal, promo.percent_off)

    @staticmethod
    def release(db: DbSession, promo_code_id: uuid.UUID | None) -> None:
        """Gives a use back (hold expired, booking cancelled). Caller's transaction."""
        if promo_code_id:
            db.execute(update(PromoCode)
                       .where(PromoCode.id == promo_code_id, PromoCode.used_count > 0)
                       .values(used_count=PromoCode.used_count - 1))
