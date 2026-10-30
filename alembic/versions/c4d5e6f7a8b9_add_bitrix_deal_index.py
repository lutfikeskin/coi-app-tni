"""add bitrix_deal_index for changed-only Bitrix syncs

Revision ID: c4d5e6f7a8b9
Revises: b3c4d5e6f7a8
Create Date: 2026-09-29
"""

import sqlalchemy as sa

from alembic import op

revision = "c4d5e6f7a8b9"
down_revision = "b3c4d5e6f7a8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("bitrix_deal_index"):
        return
    op.create_table(
        "bitrix_deal_index",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("deal_id", sa.String(length=32), nullable=False),
        sa.Column("policy_number_normalized", sa.String(length=120), nullable=False),
        sa.Column("stage_id", sa.String(length=64), nullable=True),
        sa.Column("bitrix_updated_at", sa.String(length=40), nullable=True),
        sa.Column("seen_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("length(deal_id) > 0", name="ck_bitrix_deal_index_deal_nonempty"),
        sa.CheckConstraint(
            "length(policy_number_normalized) > 0", name="ck_bitrix_deal_index_number_nonempty"
        ),
    )
    op.create_index("uq_bitrix_deal_index_deal", "bitrix_deal_index", ["deal_id"], unique=True)
    op.create_index(
        "ix_bitrix_deal_index_number", "bitrix_deal_index", ["policy_number_normalized"]
    )


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("bitrix_deal_index"):
        op.drop_table("bitrix_deal_index")
