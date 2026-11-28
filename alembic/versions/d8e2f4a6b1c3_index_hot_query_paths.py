"""Indexes for hot query paths

Postgres doesn't index foreign keys automatically. These cover the lookups
the app actually makes, matched to the queries that use them:

- reservations(user_id, created_at)   "My tickets", newest first
- reservations(event_id)              organizer bookings, analytics
- reservations(status_id, expires_at) the expiry sweep (every 60 s)
- tickets(reservation_id)             marking sold on payment, release on expiry
- tickets(ticket_type_id)             stock counts
- ticket_types(event_id)              every event page
- transactions(reservation_id)        payment lookups, analytics joins
- ledger_entries(account_id)          balances
- ledger_entries(transaction_id)      payout idempotency check
- events(organizer_id)                "Your events"
- events(start_time, id)              the paginated event list's sort order
- webhooks(event_id)                  fan-out on booking

CONCURRENTLY builds each index without blocking writes, so this can run
against a live database during a sale. It can't run inside a transaction,
hence the autocommit block; IF NOT EXISTS makes a retried run safe.

Revision ID: d8e2f4a6b1c3
Revises: 1c10daf7bb75
"""
from typing import Sequence, Union

from alembic import op

revision: str = 'd8e2f4a6b1c3'
down_revision: Union[str, None] = '1c10daf7bb75'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INDEXES = [
    ("ix_reservations_user_created", "reservations", "user_id, created_at DESC"),
    ("ix_reservations_event_id", "reservations", "event_id"),
    ("ix_reservations_status_expires", "reservations", "status_id, expires_at"),
    ("ix_tickets_reservation_id", "tickets", "reservation_id"),
    ("ix_tickets_ticket_type_id", "tickets", "ticket_type_id"),
    ("ix_ticket_types_event_id", "ticket_types", "event_id"),
    ("ix_transactions_reservation_id", "transactions", "reservation_id"),
    ("ix_ledger_entries_account_id", "ledger_entries", "account_id"),
    ("ix_ledger_entries_transaction_id", "ledger_entries", "transaction_id"),
    ("ix_events_organizer_id", "events", "organizer_id"),
    ("ix_events_start_time_id", "events", "start_time, id"),
    ("ix_webhooks_event_id", "webhooks", "event_id"),
]


def upgrade() -> None:
    with op.get_context().autocommit_block():
        for name, table, columns in INDEXES:
            op.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} ON {table} ({columns})")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for name, _, _ in INDEXES:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
