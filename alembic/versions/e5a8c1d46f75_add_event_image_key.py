"""add events.image_key

Revision ID: e5a8c1d46f75
Revises: d4f7b0c35e64
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'e5a8c1d46f75'
down_revision: Union[str, None] = 'd4f7b0c35e64'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('events', sa.Column('image_key', sa.String(200), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('events', 'image_key')
