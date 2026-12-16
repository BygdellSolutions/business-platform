"""the horse journal: a follow-up can be ticked off without a new entry

A new table only; no existing row is read or changed.

Revision ID: e8b1c4d6a2f9
Revises: d4a7c2e9f15b
Create Date: 2026-12-16
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "e8b1c4d6a2f9"
down_revision: Union[str, Sequence[str], None] = "d4a7c2e9f15b"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "horse_journal_follow_ups_done"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("entry_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("follow_up_on", sa.Date(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["organization_id", "entry_id"], ["horse_journal_entries.organization_id", "horse_journal_entries.id"],
            name="fk_horse_journal_follow_ups_done_entry", ondelete="CASCADE",
        ),
        sa.UniqueConstraint("organization_id", "entry_id", "follow_up_on", name="uq_horse_journal_follow_ups_done_entry_date"),
    )
    op.create_index("ix_horse_journal_follow_ups_done_organization_id", TABLE, ["organization_id"])


def downgrade() -> None:
    op.drop_index("ix_horse_journal_follow_ups_done_organization_id", table_name=TABLE)
    op.drop_table(TABLE)
