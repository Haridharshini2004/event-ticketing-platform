"""Cancellations and refunds

Revision ID: c66d132a6f05
Revises: d8e2f4a6b1c3
"""
import uuid
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'c66d132a6f05'
down_revision: Union[str, None] = 'd8e2f4a6b1c3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LOOKUPS = [
    ("reservation_status", "Refunded", "reservation_status_refunded"),
    ("transaction_payment_status_type", "Refunded", "transaction_payment_status_refunded"),
]


def upgrade() -> None:
    op.add_column('events', sa.Column('canceled_at', sa.DateTime(), nullable=True))
    op.add_column('events', sa.Column('cancel_reason', sa.String(length=300), nullable=True))
    op.add_column('transactions', sa.Column('refunded_at', sa.DateTime(), nullable=True))
    op.add_column('transactions', sa.Column('provider_refund_id', sa.String(length=64), nullable=True))
    for type_, name, value in LOOKUPS:
        op.execute(sa.text(
            "INSERT INTO data_lookups (id, type, name, value, description, remark, created_at, updated_at) "
            "VALUES (:id, :type, :name, :value, '', '', now(), now()) "
            "ON CONFLICT (type, value) DO NOTHING"
        ).bindparams(id=uuid.uuid4(), type=type_, name=name, value=value))


def downgrade() -> None:
    op.drop_column('transactions', 'provider_refund_id')
    op.drop_column('transactions', 'refunded_at')
    op.drop_column('events', 'cancel_reason')
    op.drop_column('events', 'canceled_at')
