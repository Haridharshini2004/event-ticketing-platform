"""unique ledger account identity

Revision ID: a1c4e7d90b21
Revises: 530f5b44c3e6
"""
from typing import Sequence, Union

from alembic import op


revision: str = 'a1c4e7d90b21'
down_revision: Union[str, None] = '530f5b44c3e6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_unique_constraint(
        'uq_ledger_account_identity', 'ledger_accounts',
        ['owner_type', 'owner_id', 'name'],
        postgresql_nulls_not_distinct=True,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint('uq_ledger_account_identity', 'ledger_accounts')
