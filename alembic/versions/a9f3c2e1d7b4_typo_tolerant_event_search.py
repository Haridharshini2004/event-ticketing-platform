"""Typo-tolerant event search (pg_trgm)

Revision ID: a9f3c2e1d7b4
Revises: b60962504a52
"""
from typing import Sequence, Union

from alembic import op

revision: str = 'a9f3c2e1d7b4'
down_revision: Union[str, None] = 'b60962504a52'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Must match SEARCH_DOCUMENT in src/event/repositories/event.py exactly, or
# Postgres won't use the index.
DOCUMENT = "(name || ' ' || venue || ' ' || location)"


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    with op.get_context().autocommit_block():
        op.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_events_search_trgm "
                   f"ON events USING gin ({DOCUMENT} gin_trgm_ops)")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_events_search_trgm")
