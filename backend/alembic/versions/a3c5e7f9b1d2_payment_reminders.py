"""payment reminders: the organization's reminder fee, and the new date and fee on a logged invoice email

Adds columns only; every existing row keeps its meaning (fee 0, no reminder date).

Revision ID: a3c5e7f9b1d2
Revises: e8b1c4d6a2f9
Create Date: 2026-12-17
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a3c5e7f9b1d2"
down_revision: Union[str, Sequence[str], None] = "e8b1c4d6a2f9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("organizations", sa.Column("reminder_fee", sa.Numeric(12, 2), server_default=sa.text("0"), nullable=False))
    op.create_check_constraint("ck_organizations_reminder_fee_range", "organizations", "reminder_fee >= 0 AND reminder_fee <= 60")
    op.add_column("invoice_emails", sa.Column("reminder_due_date", sa.Date(), nullable=True))
    op.add_column("invoice_emails", sa.Column("reminder_fee", sa.Numeric(12, 2), nullable=True))
    op.create_check_constraint("ck_invoice_emails_reminder_fee", "invoice_emails", "reminder_fee IS NULL OR (reminder_due_date IS NOT NULL AND reminder_fee >= 0)")


def downgrade() -> None:
    op.drop_constraint("ck_invoice_emails_reminder_fee", "invoice_emails", type_="check")
    op.drop_column("invoice_emails", "reminder_fee")
    op.drop_column("invoice_emails", "reminder_due_date")
    op.drop_constraint("ck_organizations_reminder_fee_range", "organizations", type_="check")
    op.drop_column("organizations", "reminder_fee")
