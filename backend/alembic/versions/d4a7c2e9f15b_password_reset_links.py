"""password recovery: a second purpose for set-password links

Revision ID: d4a7c2e9f15b
Revises: c1e3a5b7d9f0
Create Date: 2026-12-15
"""

from typing import Sequence, Union

from alembic import op

revision: str = "d4a7c2e9f15b"
down_revision: Union[str, Sequence[str], None] = "c1e3a5b7d9f0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint("ck_user_setup_tokens_purpose", "user_setup_tokens", type_="check")
    op.create_check_constraint("ck_user_setup_tokens_purpose", "user_setup_tokens", "purpose IN ('set_password', 'reset_password')")


def downgrade() -> None:
    op.execute("DELETE FROM user_setup_tokens WHERE purpose = 'reset_password'")  # short-lived links, nothing to keep
    op.drop_constraint("ck_user_setup_tokens_purpose", "user_setup_tokens", type_="check")
    op.create_check_constraint("ck_user_setup_tokens_purpose", "user_setup_tokens", "purpose IN ('set_password')")
