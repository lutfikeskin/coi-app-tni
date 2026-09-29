"""record how each Bitrix deal's policy number field was read

Revision ID: d5e6f7a8b9c0
Revises: c4d5e6f7a8b9
Create Date: 2026-09-29

A field with a note after the number ("9300157018 (switched carriers)") is
read as the number; one that cannot be read safely (two numbers, words first)
stays in the index without a number so it can be listed for fixing in Bitrix.
"""

import sqlalchemy as sa

from alembic import op

revision = "d5e6f7a8b9c0"
down_revision = "c4d5e6f7a8b9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("bitrix_deal_index") as batch:
        batch.add_column(sa.Column("raw_policy_number", sa.String(length=255), nullable=True))
        batch.add_column(sa.Column("number_issue", sa.String(length=16), nullable=True))
        batch.alter_column(
            "policy_number_normalized", existing_type=sa.String(length=120), nullable=True
        )
        batch.create_check_constraint(
            "ck_bitrix_deal_index_number_issue",
            "number_issue IS NULL OR number_issue IN ('note', 'unreadable')",
        )
        batch.create_check_constraint(
            "ck_bitrix_deal_index_number_readable",
            "policy_number_normalized IS NOT NULL OR number_issue = 'unreadable'",
        )


def downgrade() -> None:
    op.execute("DELETE FROM bitrix_deal_index WHERE policy_number_normalized IS NULL")
    with op.batch_alter_table("bitrix_deal_index") as batch:
        batch.drop_constraint("ck_bitrix_deal_index_number_readable", type_="check")
        batch.drop_constraint("ck_bitrix_deal_index_number_issue", type_="check")
        batch.alter_column(
            "policy_number_normalized", existing_type=sa.String(length=120), nullable=False
        )
        batch.drop_column("number_issue")
        batch.drop_column("raw_policy_number")
