"""add persisted COI Gmail draft operations

Revision ID: f8b2c4d6e9a1
Revises: e7a1c2d3f4b5
"""

from alembic import op
import sqlalchemy as sa


revision = "f8b2c4d6e9a1"
down_revision = "e7a1c2d3f4b5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "coi_email_operations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("operation_uuid", sa.String(length=36), nullable=False),
        sa.Column("batch_uuid", sa.String(length=36), nullable=True),
        sa.Column("policy_id", sa.Integer(), nullable=True),
        sa.Column("actor_user_id", sa.Integer(), nullable=True),
        sa.Column("sender_email", sa.String(), nullable=False),
        sa.Column("holder_name", sa.String(), nullable=True),
        sa.Column("recipients_json", sa.JSON(), nullable=False),
        sa.Column("allow_blank_recipient", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("subject", sa.String(), nullable=False),
        sa.Column("body_text", sa.Text(), nullable=False),
        sa.Column("attachment_filename", sa.String(), nullable=False),
        sa.Column("attachment_pdf", sa.LargeBinary(), nullable=True),
        sa.Column("attachment_sha256", sa.String(length=64), nullable=False),
        sa.Column("attachment_bytes", sa.Integer(), nullable=False),
        sa.Column("message_id_header", sa.String(), nullable=False),
        sa.Column("status", sa.String(), server_default="queued", nullable=False),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("provider_draft_id", sa.String(), nullable=True),
        sa.Column("provider_message_id", sa.String(), nullable=True),
        sa.Column("provider_url", sa.Text(), nullable=True),
        sa.Column("error_code", sa.String(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column("attachment_expires_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["policy_id"], ["policies.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["actor_user_id"], ["app_users.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("operation_uuid"),
        sa.UniqueConstraint("message_id_header"),
    )
    op.create_index("ix_coi_email_operations_operation_uuid", "coi_email_operations", ["operation_uuid"], unique=True)
    op.create_index("ix_coi_email_operations_batch_uuid", "coi_email_operations", ["batch_uuid"])
    op.create_index("ix_coi_email_operations_message_id_header", "coi_email_operations", ["message_id_header"], unique=True)
    op.create_index("ix_coi_email_operations_status", "coi_email_operations", ["status"])
    op.create_index("ix_coi_email_operations_created_at", "coi_email_operations", ["created_at"])
    op.create_index("ix_coi_email_operations_attachment_expires_at", "coi_email_operations", ["attachment_expires_at"])
    op.create_index("ix_coi_email_operations_actor_status", "coi_email_operations", ["actor_user_id", "status"])
    op.create_index("ix_coi_email_operations_policy_created", "coi_email_operations", ["policy_id", "created_at"])


def downgrade() -> None:
    op.drop_table("coi_email_operations")
