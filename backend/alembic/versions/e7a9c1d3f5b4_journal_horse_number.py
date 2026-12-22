"""the horse journal: every entry also has a number for its horse (1 = the horse's first entry)

The organization-wide record number says nothing to an owner ("no. 8" for a horse's first entry). The horse number is what people see:
existing entries get 1, 2, 3 ... per horse in the order they were created (the same order as the record number). Finalized entries are
frozen by a trigger, so it is switched off for the one statement that numbers the entries that already exist.

Revision ID: e7a9c1d3f5b4
Revises: d6f8a0b2c4e1
Create Date: 2026-12-22
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "e7a9c1d3f5b4"
down_revision: Union[str, Sequence[str], None] = "d6f8a0b2c4e1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "horse_journal_entries"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("horse_number", sa.Integer(), nullable=True))
    op.execute(f"ALTER TABLE {TABLE} DISABLE TRIGGER trg_horse_journal_entries_final_immutable")
    op.execute(
        f"""
        UPDATE {TABLE} t SET horse_number = n.horse_number
        FROM (SELECT id, row_number() OVER (PARTITION BY organization_id, horse_id ORDER BY number) AS horse_number FROM {TABLE}) n
        WHERE t.id = n.id
        """
    )
    op.execute(f"ALTER TABLE {TABLE} ENABLE TRIGGER trg_horse_journal_entries_final_immutable")
    op.alter_column(TABLE, "horse_number", nullable=False)
    op.create_unique_constraint(f"uq_{TABLE}_horse_number", TABLE, ["organization_id", "horse_id", "horse_number"])
    op.create_check_constraint(f"ck_{TABLE}_horse_number", TABLE, "horse_number >= 1")


def downgrade() -> None:
    op.drop_constraint(f"ck_{TABLE}_horse_number", TABLE, type_="check")
    op.drop_constraint(f"uq_{TABLE}_horse_number", TABLE, type_="unique")
    op.drop_column(TABLE, "horse_number")
