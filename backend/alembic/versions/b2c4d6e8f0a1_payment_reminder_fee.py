"""A payment can record the reminder fee paid with it, apart from the money toward the invoice.

Existing payments have no fee. `amount` keeps its meaning, so what is paid, outstanding and to be refunded is unchanged.

Revision ID: b2c4d6e8f0a1
Revises: a1b3c5d7e9f2
"""

import sqlalchemy as sa
from alembic import op

revision = "b2c4d6e8f0a1"
down_revision = "a1b3c5d7e9f2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("invoice_payments", sa.Column("fee_amount", sa.Numeric(12, 2), nullable=False, server_default="0"))
    op.drop_constraint("ck_invoice_payments_amount_sign", "invoice_payments", type_="check")
    op.create_check_constraint("ck_invoice_payments_amount_sign", "invoice_payments", "amount <> 0 OR fee_amount <> 0")


def downgrade() -> None:
    # Payment rows are append-only, so a fee-only payment cannot be removed here: the old check then refuses the downgrade.
    op.drop_constraint("ck_invoice_payments_amount_sign", "invoice_payments", type_="check")
    op.create_check_constraint("ck_invoice_payments_amount_sign", "invoice_payments", "amount <> 0")
    op.drop_column("invoice_payments", "fee_amount")
