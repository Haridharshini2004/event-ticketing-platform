"""Nightly retention: removes only what's past its time, in batches."""
from datetime import datetime, timedelta

from sqlalchemy import func, select, update

from src.audit import service as audit
from src.audit.models import AuditEvent
from src.auth.models import RefreshToken
from src.core.db import SessionLocal
from src.core.retention import purge
from src.event.models.reservation import Transaction
from src.ledger.models import LedgerEntry
from tests.test_access import purchase
from tests.test_correctness import reserve


def count(model):
    with SessionLocal() as db:
        return db.scalar(select(func.count()).select_from(model))


def test_purges_old_rows_in_batches_and_keeps_the_rest(make_sale):
    sale = make_sale(stock=3)
    purchase(sale, reserve(sale))  # financial records: must survive
    old, recent = datetime.utcnow() - timedelta(days=400), datetime.utcnow()
    with SessionLocal() as db:
        for i in range(25):
            db.add(RefreshToken(user_id=sale.user.id, family_id=sale.user.id, token_hash=f"old{i:061d}",
                                expires_at=old))
        db.add(RefreshToken(user_id=sale.user.id, family_id=sale.user.id, token_hash="live" + "0" * 60,
                            expires_at=recent + timedelta(days=10)))
        for _ in range(12):
            audit.record(db, "auth.login", actor_id=sale.user.id)
        db.commit()
        db.execute(update(AuditEvent).where(AuditEvent.id.in_(
            select(AuditEvent.id).limit(10))).values(created_at=old))
        db.commit()

    deleted = purge(batch=4)  # small batches: exercises the loop
    assert deleted["refresh_tokens"] == 25 and deleted["audit_events"] == 10
    assert count(RefreshToken) == 1 and count(AuditEvent) == 2
    assert count(Transaction) == 1 and count(LedgerEntry) == 2
    assert purge()["refresh_tokens"] == 0  # idempotent
