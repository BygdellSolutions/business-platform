"""payment reminders: the PDF of each reminder is kept, so it can be downloaded again

Additive: `invoice_reminder_pdfs`, one per reminder email (bytes, size, hashes, renderer, template), append-only
(no UPDATE or DELETE except while the organization itself is being deleted), and a unique (organization_id, id) on
`invoice_emails` so the reminder PDF can point at its email inside the same organization.

Revision ID: f1a3c5e7b9d2
Revises: b4d6f8a0c2e3
Create Date: 2026-12-17
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "f1a3c5e7b9d2"
down_revision: Union[str, Sequence[str], None] = "b4d6f8a0c2e3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_unique_constraint("uq_invoice_emails_organization_id_id", "invoice_emails", ["organization_id", "id"])
    op.create_table(
        "invoice_reminder_pdfs",
        sa.Column("invoice_id", sa.UUID(), nullable=False),
        sa.Column("invoice_email_id", sa.UUID(), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column("byte_size", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("renderer", sa.String(length=255), nullable=False),
        sa.Column("template_version", sa.Integer(), nullable=False),
        sa.Column("source_sha256", sa.String(length=64), nullable=False),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("byte_size > 0 AND byte_size = octet_length(content)", name="ck_invoice_reminder_pdfs_byte_size"),
        sa.CheckConstraint("sha256 ~ '^[0-9a-f]{64}$' AND source_sha256 ~ '^[0-9a-f]{64}$'", name="ck_invoice_reminder_pdfs_hash_shape"),
        sa.CheckConstraint("sha256 = encode(sha256(content), 'hex')", name="ck_invoice_reminder_pdfs_sha256_matches"),
        sa.CheckConstraint("substring(content from 1 for 5) = decode('255044462d', 'hex')", name="ck_invoice_reminder_pdfs_is_pdf"),
        sa.CheckConstraint("template_version >= 1 AND renderer <> ''", name="ck_invoice_reminder_pdfs_provenance"),
        sa.ForeignKeyConstraint(
            ["organization_id", "invoice_id"], ["invoices.organization_id", "invoices.id"], name="fk_invoice_reminder_pdfs_invoice_same_organization", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "invoice_email_id"], ["invoice_emails.organization_id", "invoice_emails.id"], name="fk_invoice_reminder_pdfs_email_same_organization", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "invoice_email_id", name="uq_invoice_reminder_pdfs_one_per_email"),
    )
    op.create_index(op.f("ix_invoice_reminder_pdfs_organization_id"), "invoice_reminder_pdfs", ["organization_id"])
    op.execute(
        """
        CREATE FUNCTION invoice_reminder_pdfs_append_only() RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'DELETE'
               AND current_setting('app.deleting_organization', true) = OLD.organization_id::text THEN
                RETURN OLD;
            END IF;
            RAISE EXCEPTION 'a reminder PDF is never changed or deleted' USING ERRCODE = 'check_violation';
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_invoice_reminder_pdfs_append_only
        BEFORE UPDATE OR DELETE ON invoice_reminder_pdfs
        FOR EACH ROW EXECUTE FUNCTION invoice_reminder_pdfs_append_only()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER trg_invoice_reminder_pdfs_append_only ON invoice_reminder_pdfs")
    op.execute("DROP FUNCTION invoice_reminder_pdfs_append_only()")
    op.drop_index(op.f("ix_invoice_reminder_pdfs_organization_id"), table_name="invoice_reminder_pdfs")
    op.drop_table("invoice_reminder_pdfs")
    op.drop_constraint("uq_invoice_emails_organization_id_id", "invoice_emails", type_="unique")
