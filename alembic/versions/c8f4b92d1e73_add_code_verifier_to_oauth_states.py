"""add code verifier to oauth states

Revision ID: c8f4b92d1e73
Revises: b7e2d6c9a4f1
Create Date: 2026-06-17 00:00:00.000000
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "c8f4b92d1e73"
down_revision = "b7e2d6c9a4f1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("oauth_states", sa.Column("code_verifier", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("oauth_states", "code_verifier")
