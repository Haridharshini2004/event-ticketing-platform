"""add events.high_demand

Revision ID: c3e6a9b24d53
Revises: b2d5f8a13c42
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'c3e6a9b24d53'
down_revision: Union[str, None] = 'b2d5f8a13c42'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('events', sa.Column(
        'high_demand', sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('events', 'high_demand')
