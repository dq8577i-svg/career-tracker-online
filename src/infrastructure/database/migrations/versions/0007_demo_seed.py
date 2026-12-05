"""Versioned installation state for isolated demonstration data."""

from alembic import op

revision = '0007_demo_seed'
down_revision = '0006_accounts'
branch_labels = None
depends_on = None


def upgrade():
    op.execute('''
        CREATE TABLE demo_seed_state (
            owner_id INTEGER NOT NULL REFERENCES user_account(id) ON DELETE RESTRICT,
            seed_version TEXT NOT NULL,
            baseline_at TEXT NOT NULL,
            PRIMARY KEY(owner_id, seed_version)
        )
    ''')
