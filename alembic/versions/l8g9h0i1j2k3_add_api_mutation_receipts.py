"""add durable API mutation receipts

Revision ID: l8g9h0i1j2k3
Revises: k7f8g9h0i1j2
Create Date: 2026-07-27
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "l8g9h0i1j2k3"
down_revision: Union[str, Sequence[str], None] = "k7f8g9h0i1j2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "api_mutation_receipts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("actor_user_id", sa.Integer(), nullable=False),
        sa.Column("scope", sa.String(length=100), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("result_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["actor_user_id"], ["app_users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "actor_user_id",
            "scope",
            "idempotency_key",
            name="uq_api_mutation_actor_scope_key",
        ),
    )
    op.create_index(
        "ix_api_mutation_receipts_actor_user_id",
        "api_mutation_receipts",
        ["actor_user_id"],
        unique=False,
    )
    op.create_index(
        "ix_api_mutation_receipts_created",
        "api_mutation_receipts",
        ["created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_api_mutation_receipts_created", table_name="api_mutation_receipts")
    op.drop_index("ix_api_mutation_receipts_actor_user_id", table_name="api_mutation_receipts")
    op.drop_table("api_mutation_receipts")
