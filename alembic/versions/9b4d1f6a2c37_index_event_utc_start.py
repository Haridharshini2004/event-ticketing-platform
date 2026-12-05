"""index events by their UTC start

The public list now sorts by the moment an event starts, not its local clock
time, so the index follows. Must match Event.starts_at.

Revision ID: 9b4d1f6a2c37
Revises: 7e2a9c4b1f08
"""
from alembic import op

revision = "9b4d1f6a2c37"
down_revision = "7e2a9c4b1f08"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # CONCURRENTLY: no write lock; it can't run inside a transaction.
    with op.get_context().autocommit_block():
        op.execute("CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_events_starts_at_utc "
                   "ON events (timezone('UTC', timezone(timezone, start_time)), id)")
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_events_start_time_id")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_events_start_time_id "
                   "ON events (start_time, id)")
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_events_starts_at_utc")
