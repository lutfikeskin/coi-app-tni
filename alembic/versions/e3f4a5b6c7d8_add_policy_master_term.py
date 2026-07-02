"""add policy master and term tables

Revision ID: e3f4a5b6c7d8
Revises: d2e3f4a5b6c7
Create Date: 2026-07-02
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e3f4a5b6c7d8"
down_revision: Union[str, Sequence[str], None] = "d2e3f4a5b6c7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "policy_masters",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("tenant_id", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("account_id", sa.Integer(), nullable=True),
        sa.Column("carrier_name", sa.String(), nullable=True),
        sa.Column("naic_number", sa.String(), nullable=True),
        sa.Column("policy_number_raw", sa.String(), nullable=False),
        sa.Column("policy_number_normalized", sa.String(), nullable=False),
        sa.Column("lob_code", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["account_id"], ["accounts.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_policy_masters_carrier_number",
        "policy_masters",
        ["carrier_name", "policy_number_normalized"],
        unique=False,
    )

    op.create_table(
        "policy_terms",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("tenant_id", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("policy_master_id", sa.Integer(), nullable=False),
        sa.Column("term_sequence", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("effective_date", sa.Date(), nullable=True),
        sa.Column("expiration_date", sa.Date(), nullable=True),
        sa.Column("term_status", sa.String(), nullable=False, server_default="active"),
        sa.Column("written_premium_cents", sa.Integer(), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="USD"),
        sa.Column("source_system", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["policy_master_id"], ["policy_masters.id"]),
        sa.PrimaryKeyConstraint("id"),
    )

    with op.batch_alter_table("policies", schema=None) as batch_op:
        batch_op.add_column(sa.Column("policy_master_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("policy_term_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key("fk_policies_policy_master_id", "policy_masters", ["policy_master_id"], ["id"])
        batch_op.create_foreign_key("fk_policies_policy_term_id", "policy_terms", ["policy_term_id"], ["id"])


def downgrade() -> None:
    with op.batch_alter_table("policies", schema=None) as batch_op:
        batch_op.drop_constraint("fk_policies_policy_term_id", type_="foreignkey")
        batch_op.drop_constraint("fk_policies_policy_master_id", type_="foreignkey")
        batch_op.drop_column("policy_term_id")
        batch_op.drop_column("policy_master_id")

    op.drop_table("policy_terms")
    op.drop_index("ix_policy_masters_carrier_number", table_name="policy_masters")
    op.drop_table("policy_masters")
