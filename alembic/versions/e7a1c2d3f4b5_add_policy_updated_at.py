"""add policy updated timestamp and recency index

Revision ID: e7a1c2d3f4b5
Revises: d9e8f7a6b5c4
Create Date: 2026-06-19 00:00:00.000000
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "e7a1c2d3f4b5"
down_revision = "d9e8f7a6b5c4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("policies", schema=None) as batch_op:
        batch_op.add_column(sa.Column("updated_at", sa.DateTime(), nullable=True))

    op.execute(
        "UPDATE policies "
        "SET updated_at = COALESCE(created_at, CURRENT_TIMESTAMP) "
        "WHERE updated_at IS NULL"
    )

    with op.batch_alter_table("policies", schema=None) as batch_op:
        batch_op.alter_column("updated_at", existing_type=sa.DateTime(), nullable=False)

    op.create_index(
        "ix_policies_updated_at_id",
        "policies",
        ["updated_at", "id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_policies_updated_at_id", table_name="policies")
    with op.batch_alter_table("policies", schema=None) as batch_op:
        batch_op.drop_column("updated_at")
