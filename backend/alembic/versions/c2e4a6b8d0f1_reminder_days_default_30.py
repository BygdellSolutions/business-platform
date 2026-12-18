"""A new organization's reminder days start at 30

Organizations that already exist keep the value they have; only the default for new rows changes.

Revision ID: c2e4a6b8d0f1
Revises: f1a3c5e7b9d2
Create Date: 2026-12-18
"""

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "c2e4a6b8d0f1"
down_revision: Union[str, Sequence[str], None] = "f1a3c5e7b9d2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column("organizations", "reminder_days", server_default=sa.text("30"))


def downgrade() -> None:
    op.alter_column("organizations", "reminder_days", server_default=sa.text("10"))
