"""reservations.checked_in_at

Revision ID: afc5be14a8ed
Revises: b44f20d9b5a5
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'afc5be14a8ed'
down_revision: Union[str, None] = 'b44f20d9b5a5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('reservations', sa.Column('checked_in_at', sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column('reservations', 'checked_in_at')
