"""add webhooks and webhook deliveries

Revision ID: d4f7b0c35e64
Revises: c3e6a9b24d53
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'd4f7b0c35e64'
down_revision: Union[str, None] = 'c3e6a9b24d53'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _base_columns():
    return (
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
    )


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'webhooks',
        sa.Column('organizer_id', sa.Uuid(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('event_id', sa.Uuid(), sa.ForeignKey('events.id'), nullable=True),
        sa.Column('target_url', sa.String(500), nullable=False),
        sa.Column('secret', sa.String(100), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        *_base_columns(),
    )
    op.create_index('ix_webhooks_organizer_id', 'webhooks', ['organizer_id'])
    op.create_table(
        'webhook_deliveries',
        sa.Column('webhook_id', sa.Uuid(), sa.ForeignKey('webhooks.id'), nullable=False),
        sa.Column('event_type', sa.String(50), nullable=False),
        sa.Column('payload', sa.JSON(), nullable=False),
        sa.Column('status', sa.String(20), nullable=False),
        sa.Column('attempt_count', sa.Integer(), nullable=False),
        sa.Column('last_error', sa.Text(), nullable=True),
        sa.Column('next_retry_at', sa.DateTime(), nullable=True),
        *_base_columns(),
    )
    op.create_index(
        'ix_webhook_deliveries_webhook_id', 'webhook_deliveries', ['webhook_id'])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('webhook_deliveries')
    op.drop_table('webhooks')
