"""add one-time web authentication attempts

Revision ID: g3b4c5d6e7f8
Revises: f2a3b4c5d6e7
Create Date: 2026-07-13
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "g3b4c5d6e7f8"
down_revision: Union[str, Sequence[str], None] = "f2a3b4c5d6e7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "web_auth_attempts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("state_hash", sa.String(length=64), nullable=False),
        sa.Column("binding_hash", sa.String(length=64), nullable=False),
        sa.Column("code_verifier", sa.String(length=128), nullable=False),
        sa.Column("nonce", sa.String(length=128), nullable=False),
        sa.Column("return_to", sa.String(length=500), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("consumed_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_web_auth_attempts_state_hash", "web_auth_attempts", ["state_hash"], unique=True)
    op.create_index("ix_web_auth_attempts_binding_hash", "web_auth_attempts", ["binding_hash"])
    op.create_index("ix_web_auth_attempts_expires_at", "web_auth_attempts", ["expires_at"])
    op.create_index("ix_web_auth_attempts_consumed_at", "web_auth_attempts", ["consumed_at"])


def downgrade() -> None:
    op.drop_index("ix_web_auth_attempts_consumed_at", table_name="web_auth_attempts")
    op.drop_index("ix_web_auth_attempts_expires_at", table_name="web_auth_attempts")
    op.drop_index("ix_web_auth_attempts_binding_hash", table_name="web_auth_attempts")
    op.drop_index("ix_web_auth_attempts_state_hash", table_name="web_auth_attempts")
    op.drop_table("web_auth_attempts")
