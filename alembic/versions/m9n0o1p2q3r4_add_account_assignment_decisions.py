"""add durable account assignment decisions

Revision ID: m9n0o1p2q3r4
Revises: l8g9h0i1j2k3
Create Date: 2026-07-28
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "m9n0o1p2q3r4"
down_revision: Union[str, Sequence[str], None] = "l8g9h0i1j2k3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "account_assignment_decisions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("policy_id", sa.Integer(), sa.ForeignKey("policies.id"), nullable=False),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("accounts.id"), nullable=True),
        sa.Column("customer_id", sa.Integer(), sa.ForeignKey("customers.id"), nullable=True),
        sa.Column("action", sa.String(), nullable=False),
        sa.Column("evidence_categories", sa.JSON(), nullable=False),
        sa.Column("actor_id", sa.Integer(), nullable=True),
        sa.Column("correlation_id", sa.String(), nullable=True),
        sa.Column("idempotency_key", sa.String(), nullable=False),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("supersedes_id", sa.Integer(), sa.ForeignKey("account_assignment_decisions.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_assignment_decisions_policy", "account_assignment_decisions", ["policy_id"])
    op.create_index("ix_assignment_decisions_account", "account_assignment_decisions", ["account_id"])
    op.create_index("ix_assignment_decisions_customer", "account_assignment_decisions", ["customer_id"])
    op.create_index("uq_assignment_decision_tenant_idempotency", "account_assignment_decisions", ["tenant_id", "idempotency_key"], unique=True)


def downgrade() -> None:
    op.drop_index("uq_assignment_decision_tenant_idempotency", table_name="account_assignment_decisions")
    op.drop_index("ix_assignment_decisions_customer", table_name="account_assignment_decisions")
    op.drop_index("ix_assignment_decisions_account", table_name="account_assignment_decisions")
    op.drop_index("ix_assignment_decisions_policy", table_name="account_assignment_decisions")
    op.drop_table("account_assignment_decisions")
