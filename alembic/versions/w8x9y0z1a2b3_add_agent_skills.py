"""add agency-authored assistant skills

Revision ID: w8x9y0z1a2b3
Revises: v7w8x9y0z1a2
"""

import sqlalchemy as sa

from alembic import op

revision = "w8x9y0z1a2b3"
down_revision = "v7w8x9y0z1a2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "agent_skills",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), nullable=False),
        sa.Column("key", sa.String(64), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("description", sa.String(300), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("content_sha256", sa.String(64), nullable=False),
        sa.Column(
            "created_by_user_id",
            sa.Integer(),
            sa.ForeignKey("app_users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "updated_by_user_id",
            sa.Integer(),
            sa.ForeignKey("app_users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("tenant_id", "key", name="uq_agent_skills_key"),
        sa.CheckConstraint("kind IN ('guide', 'workflow')", name="ck_agent_skills_kind"),
        sa.CheckConstraint("status IN ('active', 'disabled')", name="ck_agent_skills_status"),
        sa.CheckConstraint("version > 0", name="ck_agent_skills_version"),
    )
    op.create_index("ix_agent_skills_tenant_status", "agent_skills", ["tenant_id", "status"])


def downgrade() -> None:
    op.drop_index("ix_agent_skills_tenant_status", table_name="agent_skills")
    op.drop_table("agent_skills")
