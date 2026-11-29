"""Ledger: running balances, and the clearing account split into 8 shards

Revision ID: 3d5b9e2f7c41
Revises: a9f3c2e1d7b4
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = '3d5b9e2f7c41'
down_revision: Union[str, None] = 'a9f3c2e1d7b4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SHARDS = 8


def upgrade() -> None:
    op.add_column('ledger_accounts', sa.Column(
        'balance', sa.Numeric(14, 2), nullable=False, server_default='0'))
    for i in range(SHARDS):
        op.execute(f"""
            INSERT INTO ledger_accounts (id, owner_type, owner_id, name, created_at, updated_at)
            VALUES (gen_random_uuid(), 'platform', NULL, 'platform_clearing:{i}', now(), now())
            ON CONFLICT DO NOTHING""")
    # Move each clearing entry to its shard: the uuid's last byte mod 8,
    # exactly as clearing_account_name() computes it in Python.
    op.execute(f"""
        UPDATE ledger_entries e SET account_id = shard.id
        FROM ledger_accounts old, ledger_accounts shard
        WHERE e.account_id = old.id AND old.name = 'platform_clearing'
          AND shard.name = 'platform_clearing:' || (get_byte(uuid_send(e.transaction_id), 15) % {SHARDS})""")
    op.execute("DELETE FROM ledger_accounts WHERE name = 'platform_clearing'")
    # Recompute running balances (and each entry's balance_after) from history.
    op.execute("""
        UPDATE ledger_entries e SET balance_after = r.running
        FROM (SELECT id, sum(CASE WHEN direction = 'credit' THEN amount ELSE -amount END)
                     OVER (PARTITION BY account_id ORDER BY created_at, id) AS running
              FROM ledger_entries) r
        WHERE e.id = r.id""")
    op.execute("""
        UPDATE ledger_accounts a SET balance = coalesce(s.total, 0)
        FROM (SELECT account_id, sum(CASE WHEN direction = 'credit' THEN amount ELSE -amount END) AS total
              FROM ledger_entries GROUP BY account_id) s
        WHERE a.id = s.account_id""")


def downgrade() -> None:
    op.execute("""
        INSERT INTO ledger_accounts (id, owner_type, owner_id, name, created_at, updated_at)
        VALUES (gen_random_uuid(), 'platform', NULL, 'platform_clearing', now(), now())
        ON CONFLICT DO NOTHING""")
    op.execute("""
        UPDATE ledger_entries e SET account_id = (SELECT id FROM ledger_accounts WHERE name = 'platform_clearing')
        FROM ledger_accounts shard WHERE e.account_id = shard.id AND shard.name LIKE 'platform_clearing:%'""")
    op.execute("DELETE FROM ledger_accounts WHERE name LIKE 'platform_clearing:%'")
    op.drop_column('ledger_accounts', 'balance')
