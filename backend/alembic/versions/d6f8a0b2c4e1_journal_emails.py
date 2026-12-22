"""journal emails: a log of every attempt to email a finalized journal entry's PDF to the horse's owner

The same log as `receipt_emails`, for a journal entry. The foreign key is composite (organization_id, entry_id), so the database refuses
a log row for another organization's entry. No entry text and no copy of the PDF is stored, only the hash of what was attached.

Revision ID: d6f8a0b2c4e1
Revises: c2e4a6b8d0f1
Create Date: 2026-12-22
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d6f8a0b2c4e1"
down_revision: Union[str, Sequence[str], None] = "c2e4a6b8d0f1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "journal_emails",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("entry_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("to_email", sa.String(254), nullable=False),
        sa.Column("reply_to", sa.String(254), nullable=True),
        sa.Column("sender_address", sa.String(254), nullable=False),
        sa.Column("subject", sa.String(200), nullable=False),
        sa.Column("note", sa.String(2000), nullable=True),
        sa.Column("pdf_sha256", sa.String(64), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("error", sa.String(32), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["organization_id", "entry_id"], ["horse_journal_entries.organization_id", "horse_journal_entries.id"], ondelete="RESTRICT", name="fk_journal_emails_entry_same_organization"
        ),
        sa.CheckConstraint("status IN ('sent', 'queued', 'failed')", name="ck_journal_emails_status"),
        sa.CheckConstraint("pdf_sha256 ~ '^[0-9a-f]{64}$'", name="ck_journal_emails_hash_shape"),
    )
    op.create_index("ix_journal_emails_organization_id", "journal_emails", ["organization_id"])
    op.create_index("ix_journal_emails_entry", "journal_emails", ["organization_id", "entry_id", "created_at"])
    op.create_index("ix_journal_emails_organization_created", "journal_emails", ["organization_id", "created_at"])


def downgrade() -> None:
    op.drop_table("journal_emails")
