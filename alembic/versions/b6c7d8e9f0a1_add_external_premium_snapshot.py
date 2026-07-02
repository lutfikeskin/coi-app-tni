"""add external premium snapshot cache and history

Revision ID: b6c7d8e9f0a1
Revises: a5b6c7d8e9f0
Create Date: 2026-07-02
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision: str = "b6c7d8e9f0a1"
down_revision: Union[str, Sequence[str], None] = "a5b6c7d8e9f0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = inspect(bind)
    policy_cols = {col["name"] for col in insp.get_columns("policies")}
    table_names = set(insp.get_table_names())

    columns_to_add = [
        ("bitrix_premium", sa.Column("bitrix_premium", sa.String(), nullable=True)),
        ("bitrix_premium_amount", sa.Column("bitrix_premium_amount", sa.String(), nullable=True)),
        (
            "bitrix_premium_currency",
            sa.Column("bitrix_premium_currency", sa.String(length=3), nullable=True),
        ),
    ]
    missing_columns = [
        column for name, column in columns_to_add if name not in policy_cols
    ]
    if missing_columns:
        with op.batch_alter_table("policies", schema=None) as batch_op:
            for column in missing_columns:
                batch_op.add_column(column)

    if "external_premium_snapshots" not in table_names:
        op.create_table(
            "external_premium_snapshots",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("policy_id", sa.Integer(), nullable=False),
            sa.Column("integration", sa.String(), nullable=False),
            sa.Column("external_deal_id", sa.String(), nullable=True),
            sa.Column("premium", sa.String(), nullable=True),
            sa.Column("premium_amount", sa.String(), nullable=True),
            sa.Column("premium_currency", sa.String(length=3), nullable=True),
            sa.Column("match_status", sa.String(), nullable=True),
            sa.Column("applied_to_policy", sa.Boolean(), nullable=False, server_default="0"),
            sa.Column("sync_run_id", sa.Integer(), nullable=True),
            sa.Column("synced_at", sa.DateTime(), nullable=False),
            sa.ForeignKeyConstraint(["policy_id"], ["policies.id"]),
            sa.ForeignKeyConstraint(["sync_run_id"], ["integration_sync_runs.id"]),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index(
            "ix_external_premium_snapshots_policy_synced",
            "external_premium_snapshots",
            ["policy_id", "synced_at"],
            unique=False,
        )


def downgrade() -> None:
    bind = op.get_bind()
    insp = inspect(bind)
    table_names = set(insp.get_table_names())
    if "external_premium_snapshots" in table_names:
        op.drop_index(
            "ix_external_premium_snapshots_policy_synced",
            table_name="external_premium_snapshots",
        )
        op.drop_table("external_premium_snapshots")

    policy_cols = {col["name"] for col in insp.get_columns("policies")}
    drops = [
        name
        for name in ("bitrix_premium_currency", "bitrix_premium_amount", "bitrix_premium")
        if name in policy_cols
    ]
    if drops:
        with op.batch_alter_table("policies", schema=None) as batch_op:
            for name in drops:
                batch_op.drop_column(name)
