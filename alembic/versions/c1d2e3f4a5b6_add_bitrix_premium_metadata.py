"""add bitrix premium metadata and integration sync runs

Revision ID: c1d2e3f4a5b6
Revises: b0c1d2e3f4a5
Create Date: 2026-07-02
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c1d2e3f4a5b6"
down_revision: Union[str, Sequence[str], None] = "b0c1d2e3f4a5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("policies", schema=None) as batch_op:
        batch_op.add_column(sa.Column("premium_amount", sa.String(), nullable=True))
        batch_op.add_column(sa.Column("premium_currency", sa.String(length=3), nullable=True))
        batch_op.add_column(sa.Column("premium_source", sa.String(), nullable=True))
        batch_op.add_column(sa.Column("premium_synced_at", sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column("premium_match_status", sa.String(), nullable=True))
        batch_op.add_column(sa.Column("bitrix_deal_id", sa.String(), nullable=True))
        batch_op.create_index("ix_policies_bitrix_deal_id", ["bitrix_deal_id"], unique=False)

    op.create_table(
        "integration_sync_runs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("integration", sa.String(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("fetched", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("auto_matched", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("unchanged", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("skipped_protected", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("needs_review", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("no_match", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_integration_sync_runs_integration_started",
        "integration_sync_runs",
        ["integration", "started_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_integration_sync_runs_integration_started", table_name="integration_sync_runs")
    op.drop_table("integration_sync_runs")
    with op.batch_alter_table("policies", schema=None) as batch_op:
        batch_op.drop_index("ix_policies_bitrix_deal_id")
        batch_op.drop_column("bitrix_deal_id")
        batch_op.drop_column("premium_match_status")
        batch_op.drop_column("premium_synced_at")
        batch_op.drop_column("premium_source")
        batch_op.drop_column("premium_currency")
        batch_op.drop_column("premium_amount")
