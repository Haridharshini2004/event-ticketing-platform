"""roles.self_assignable; seed the attendee and organizer roles

Revision ID: f6b9d2e57a86
Revises: e5a8c1d46f75
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'f6b9d2e57a86'
down_revision: Union[str, None] = 'e5a8c1d46f75'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PUBLIC_ROLES = [("attendee", "ATT"), ("organizer", "ORG")]


def upgrade() -> None:
    op.add_column('roles', sa.Column(
        'self_assignable', sa.Boolean(), nullable=False,
        server_default=sa.false()))
    for name, code in PUBLIC_ROLES:
        op.execute(sa.text(
            "INSERT INTO roles (id, name, code, self_assignable, created_at, updated_at) "
            "SELECT gen_random_uuid(), :name, :code, true, now(), now() "
            "WHERE NOT EXISTS (SELECT 1 FROM roles WHERE code = :code)"
        ).bindparams(name=name, code=code))
    # Existing roles with these codes become sign-up roles; every other role
    # now needs an admin to grant it.
    op.execute(sa.text(
        "UPDATE roles SET self_assignable = true WHERE code IN ('ATT', 'ORG')"))


def downgrade() -> None:
    op.drop_column('roles', 'self_assignable')
