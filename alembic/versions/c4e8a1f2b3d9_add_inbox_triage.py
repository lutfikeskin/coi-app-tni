"""add inbox triage tables for shadow-mode COI request detection

Revision ID: c4e8a1f2b3d9
Revises: e6f7a8b9c0d1
"""

import sqlalchemy as sa

from alembic import op

revision = "c4e8a1f2b3d9"
down_revision = "e6f7a8b9c0d1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "inbox_mailbox_credentials",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), nullable=False),
        sa.Column("mailbox_email", sa.String(length=320), nullable=False),
        sa.Column("google_subject", sa.String(length=255), nullable=False),
        sa.Column("encrypted_refresh_token", sa.LargeBinary(), nullable=False),
        sa.Column("granted_scopes", sa.JSON(), nullable=False),
        sa.Column(
            "connected_by_user_id",
            sa.Integer(),
            sa.ForeignKey("app_users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("last_polled_at", sa.DateTime(), nullable=True),
        sa.Column("last_poll_status", sa.String(length=32), nullable=True),
        sa.Column("invalidated_at", sa.DateTime(), nullable=True),
        sa.Column("invalid_reason", sa.String(length=255), nullable=True),
        sa.CheckConstraint("tenant_id > 0", name="ck_inbox_mailbox_credentials_tenant_positive"),
        sa.UniqueConstraint(
            "tenant_id", "mailbox_email", name="uq_inbox_mailbox_credentials_mailbox"
        ),
    )
    op.create_index(
        "ix_inbox_mailbox_credentials_connected_by",
        "inbox_mailbox_credentials",
        ["connected_by_user_id"],
    )

    op.create_table(
        "inbox_triage_messages",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), nullable=False),
        sa.Column("mailbox_email", sa.String(length=320), nullable=False),
        sa.Column("gmail_message_id", sa.String(length=64), nullable=False),
        sa.Column("gmail_thread_id", sa.String(length=64), nullable=False),
        sa.Column("received_at", sa.DateTime(), nullable=False),
        sa.Column("sender_email", sa.String(length=320), nullable=False),
        sa.Column("subject", sa.String(length=300), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("classifier", sa.String(length=16), nullable=True),
        sa.Column("coi_probability", sa.Float(), nullable=True),
        sa.Column("endorsement_probability", sa.Float(), nullable=True),
        sa.Column("automated_probability", sa.Float(), nullable=True),
        sa.Column("urgency_level", sa.Integer(), nullable=True),
        sa.Column("decision", sa.String(length=16), nullable=True),
        sa.Column("details", sa.JSON(), nullable=True),
        sa.Column("match_status", sa.String(length=16), nullable=True),
        sa.Column(
            "matched_policy_id",
            sa.Integer(),
            sa.ForeignKey("policies.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("candidate_count", sa.Integer(), nullable=False),
        sa.Column("precheck", sa.JSON(), nullable=True),
        sa.Column("gate_input_tokens", sa.Integer(), nullable=True),
        sa.Column("extract_input_tokens", sa.Integer(), nullable=True),
        sa.Column("extract_output_tokens", sa.Integer(), nullable=True),
        sa.Column("review_is_coi", sa.Boolean(), nullable=True),
        sa.Column("review_details_ok", sa.Boolean(), nullable=True),
        sa.Column(
            "reviewed_by_user_id",
            sa.Integer(),
            sa.ForeignKey("app_users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("reviewed_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("tenant_id > 0", name="ck_inbox_triage_messages_tenant_positive"),
        sa.CheckConstraint(
            "status IN ('pending', 'done', 'failed')", name="ck_inbox_triage_messages_status"
        ),
        sa.CheckConstraint(
            "decision IS NULL OR decision IN ('coi', 'review', 'not_coi')",
            name="ck_inbox_triage_messages_decision",
        ),
        sa.CheckConstraint(
            "classifier IS NULL OR classifier IN ('jev', 'gemini')",
            name="ck_inbox_triage_messages_classifier",
        ),
        sa.CheckConstraint(
            "match_status IS NULL OR match_status IN "
            "('policy_number', 'name', 'ambiguous', 'not_found', 'no_details')",
            name="ck_inbox_triage_messages_match_status",
        ),
        sa.CheckConstraint("attempts >= 0", name="ck_inbox_triage_messages_attempts"),
        sa.CheckConstraint("candidate_count >= 0", name="ck_inbox_triage_messages_candidates"),
        sa.CheckConstraint(
            "urgency_level IS NULL OR urgency_level BETWEEN 0 AND 2",
            name="ck_inbox_triage_messages_urgency",
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "mailbox_email",
            "gmail_message_id",
            name="uq_inbox_triage_messages_message",
        ),
    )
    op.create_index(
        "ix_inbox_triage_messages_received", "inbox_triage_messages", ["tenant_id", "received_at"]
    )
    op.create_index("ix_inbox_triage_messages_status", "inbox_triage_messages", ["status"])
    op.create_index(
        "ix_inbox_triage_messages_policy", "inbox_triage_messages", ["matched_policy_id"]
    )
    op.create_index(
        "ix_inbox_triage_messages_reviewer", "inbox_triage_messages", ["reviewed_by_user_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_inbox_triage_messages_reviewer", table_name="inbox_triage_messages")
    op.drop_index("ix_inbox_triage_messages_policy", table_name="inbox_triage_messages")
    op.drop_index("ix_inbox_triage_messages_status", table_name="inbox_triage_messages")
    op.drop_index("ix_inbox_triage_messages_received", table_name="inbox_triage_messages")
    op.drop_table("inbox_triage_messages")
    op.drop_index(
        "ix_inbox_mailbox_credentials_connected_by", table_name="inbox_mailbox_credentials"
    )
    op.drop_table("inbox_mailbox_credentials")
