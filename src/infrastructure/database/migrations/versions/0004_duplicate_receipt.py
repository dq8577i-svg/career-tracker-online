"""Make a successful duplicate confirmation consumable once across requests."""

from alembic import op

revision = "0004_duplicate_receipt"
down_revision = "0003_process"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE operation_receipt ADD COLUMN confirmation_digest TEXT")
    op.execute(
        "CREATE UNIQUE INDEX receipt_confirmation_digest ON operation_receipt(confirmation_digest) "
        "WHERE confirmation_digest IS NOT NULL"
    )
