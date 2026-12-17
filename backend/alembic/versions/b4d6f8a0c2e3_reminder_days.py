"""the organization's default number of days a payment reminder gives to pay

Adds one column; existing organizations get 10.

Revision ID: b4d6f8a0c2e3
Revises: a3c5e7f9b1d2
Create Date: 2026-12-17
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b4d6f8a0c2e3"
down_revision: Union[str, Sequence[str], None] = "a3c5e7f9b1d2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("organizations", sa.Column("reminder_days", sa.SmallInteger(), server_default=sa.text("10"), nullable=False))
    op.create_check_constraint("ck_organizations_reminder_days_range", "organizations", "reminder_days >= 1 AND reminder_days <= 90")


def downgrade() -> None:
    op.drop_constraint("ck_organizations_reminder_days_range", "organizations", type_="check")
    op.drop_column("organizations", "reminder_days")
