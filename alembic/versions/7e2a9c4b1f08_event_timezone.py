"""event time zone

Existing events get UTC, which is how their times were already treated.

Revision ID: 7e2a9c4b1f08
Revises: 3d5b9e2f7c41
"""
import sqlalchemy as sa

from alembic import op

revision = "7e2a9c4b1f08"
down_revision = "3d5b9e2f7c41"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A constant default: no table rewrite.
    op.add_column("events", sa.Column("timezone", sa.String(64), nullable=False, server_default="UTC"))


def downgrade() -> None:
    op.drop_column("events", "timezone")
