"""seed status lookups the booking flow requires

Revision ID: b2d5f8a13c42
Revises: a1c4e7d90b21
"""
import uuid
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'b2d5f8a13c42'
down_revision: Union[str, None] = 'a1c4e7d90b21'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


LOOKUPS = [
    ("reservation_status", "Confirmed", "reservation_status_confirmed"),
    ("reservation_status", "Canceled", "reservation_status_canceled"),
    ("reservation_status", "Completed", "reservation_status_completed"),
    ("ticket_status", "Active", "ticket_status_active"),
    ("ticket_status", "Sold", "ticket_status_sold"),
    ("transaction_payment_status_type", "Completed",
     "transaction_payment_status_completed"),
]


def upgrade() -> None:
    """Upgrade schema."""
    for type_, name, value in LOOKUPS:
        op.execute(sa.text(
            "INSERT INTO data_lookups "
            "(id, type, name, value, description, remark, created_at, updated_at) "
            "VALUES (:id, :type, :name, :value, '', '', now(), now()) "
            "ON CONFLICT (type, value) DO NOTHING"
        ).bindparams(id=uuid.uuid4(), type=type_, name=name, value=value))


def downgrade() -> None:
    """Downgrade schema."""
    # Rows may be referenced by reservations and tickets; leave them.
