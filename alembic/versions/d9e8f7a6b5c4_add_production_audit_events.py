"""add production audit events

Revision ID: d9e8f7a6b5c4
Revises: a1b2c3d4e5f7, c8f4b92d1e73
Create Date: 2026-06-18 00:00:00.000000
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "d9e8f7a6b5c4"
down_revision = ("a1b2c3d4e5f7", "c8f4b92d1e73")
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "audit_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("event_uuid", sa.String(length=36), nullable=False),
        sa.Column("timestamp", sa.DateTime(), nullable=False),
        sa.Column("actor_user_id", sa.Integer(), nullable=True),
        sa.Column("actor_email", sa.String(), nullable=True),
        sa.Column("actor_role", sa.String(), nullable=True),
        sa.Column("action", sa.String(), nullable=False),
        sa.Column("category", sa.String(), nullable=False),
        sa.Column("outcome", sa.String(), nullable=False),
        sa.Column("correlation_id", sa.String(), nullable=True),
        sa.Column("object_type", sa.String(), nullable=True),
        sa.Column("object_id", sa.String(), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.ForeignKeyConstraint(["actor_user_id"], ["app_users.id"], ondelete="SET NULL"),
    )
    op.create_index("ix_audit_events_event_uuid", "audit_events", ["event_uuid"], unique=True)
    for column in ("timestamp", "actor_user_id", "actor_email", "action", "category", "outcome", "correlation_id"):
        op.create_index(f"ix_audit_events_{column}", "audit_events", [column], unique=False)
    op.create_index("ix_audit_events_object", "audit_events", ["object_type", "object_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_audit_events_object", table_name="audit_events")
    for column in reversed(("timestamp", "actor_user_id", "actor_email", "action", "category", "outcome", "correlation_id")):
        op.drop_index(f"ix_audit_events_{column}", table_name="audit_events")
    op.drop_index("ix_audit_events_event_uuid", table_name="audit_events")
    op.drop_table("audit_events")
