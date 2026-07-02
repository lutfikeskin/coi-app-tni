"""add policy transaction ledger tables

Revision ID: a5b6c7d8e9f0
Revises: f4a5b6c7d8e9
Create Date: 2026-07-02
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a5b6c7d8e9f0"
down_revision: Union[str, Sequence[str], None] = "f4a5b6c7d8e9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "policy_transactions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("tenant_id", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("policy_term_id", sa.Integer(), nullable=False),
        sa.Column("transaction_type", sa.String(), nullable=False),
        sa.Column("transaction_status", sa.String(), nullable=False, server_default="posted"),
        sa.Column("transaction_effective_at", sa.DateTime(), nullable=True),
        sa.Column("recorded_at", sa.DateTime(), nullable=True),
        sa.Column("premium_delta_cents", sa.Integer(), nullable=True),
        sa.Column("change_summary", sa.String(), nullable=True),
        sa.Column("raw_payload", sa.JSON(), nullable=True),
        sa.ForeignKeyConstraint(["policy_term_id"], ["policy_terms.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "policy_links",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("tenant_id", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("from_master_id", sa.Integer(), nullable=False),
        sa.Column("to_master_id", sa.Integer(), nullable=False),
        sa.Column("link_type", sa.String(), nullable=False),
        sa.ForeignKeyConstraint(["from_master_id"], ["policy_masters.id"]),
        sa.ForeignKeyConstraint(["to_master_id"], ["policy_masters.id"]),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("policy_links")
    op.drop_table("policy_transactions")
