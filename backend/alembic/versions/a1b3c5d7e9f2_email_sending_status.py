"""An email is recorded before it is sent: the three email logs also allow the status `sending`.

A row left at `sending` means the request died between recording and hearing back, so the email may or may not have gone out.

Revision ID: a1b3c5d7e9f2
Revises: e7a9c1d3f5b4
"""

from alembic import op

revision = "a1b3c5d7e9f2"
down_revision = "e7a9c1d3f5b4"
branch_labels = None
depends_on = None

TABLES = ("invoice_emails", "receipt_emails", "journal_emails")


def upgrade() -> None:
    for table in TABLES:
        op.drop_constraint(f"ck_{table}_status", table, type_="check")
        op.create_check_constraint(f"ck_{table}_status", table, "status IN ('sending', 'sent', 'queued', 'failed')")


def downgrade() -> None:
    for table in TABLES:
        op.execute(f"UPDATE {table} SET status = 'failed', error = 'unavailable' WHERE status = 'sending'")
        op.drop_constraint(f"ck_{table}_status", table, type_="check")
        op.create_check_constraint(f"ck_{table}_status", table, "status IN ('sent', 'queued', 'failed')")
