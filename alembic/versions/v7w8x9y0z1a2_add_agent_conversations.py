"""add in-app assistant conversations, runs, tool calls, actions and budgets

Revision ID: v7w8x9y0z1a2
Revises: u6v7w8x9y0z1
"""

import sqlalchemy as sa

from alembic import op

revision = "v7w8x9y0z1a2"
down_revision = "u6v7w8x9y0z1"
branch_labels = None
depends_on = None

_RUNNING = sa.text("status = 'running'")


def upgrade() -> None:
    op.create_table(
        "agent_sessions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), nullable=False),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("app_users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("title", sa.String(80), nullable=True),
        sa.Column("model", sa.String(128), nullable=False),
        sa.Column("codec", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("tenant_id", "user_id", "id", name="uq_agent_sessions_owner"),
        sa.CheckConstraint("version > 0", name="ck_agent_sessions_version"),
        sa.CheckConstraint("status IN ('active', 'closed')", name="ck_agent_sessions_status"),
    )
    op.create_index(
        "ix_agent_sessions_owner_updated",
        "agent_sessions",
        ["tenant_id", "user_id", "updated_at"],
    )

    op.create_table(
        "agent_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("session_id", sa.String(36), nullable=False),
        sa.Column("turn_number", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("idempotency_key", sa.String(64), nullable=False),
        sa.Column("request_digest", sa.String(64), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("fence", sa.Integer(), nullable=False),
        sa.Column("lease_expires_at", sa.DateTime(), nullable=False),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False),
        sa.Column("page_context", sa.JSON(), nullable=True),
        sa.Column("evidence", sa.JSON(), nullable=True),
        sa.Column("codec", sa.String(64), nullable=True),
        sa.Column("native_history", sa.JSON(), nullable=True),
        sa.Column("manifest", sa.JSON(), nullable=True),
        sa.Column("error_code", sa.String(80), nullable=True),
        sa.Column("reserved_tokens", sa.Integer(), nullable=False),
        sa.Column("charged_tokens", sa.Integer(), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("model_requests", sa.Integer(), nullable=False),
        sa.Column("tool_calls", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(
            ["tenant_id", "user_id", "session_id"],
            ["agent_sessions.tenant_id", "agent_sessions.user_id", "agent_sessions.id"],
            ondelete="CASCADE",
            name="fk_agent_runs_session_owner",
        ),
        sa.UniqueConstraint("tenant_id", "session_id", "id", name="uq_agent_runs_scope"),
        sa.UniqueConstraint("session_id", "idempotency_key", name="uq_agent_runs_idempotency"),
        sa.UniqueConstraint("session_id", "turn_number", name="uq_agent_runs_turn"),
        sa.CheckConstraint(
            "status IN ('running', 'completed', 'failed', 'cancelled', 'interrupted')",
            name="ck_agent_runs_status",
        ),
        sa.CheckConstraint(
            "fence > 0 AND turn_number > 0 AND reserved_tokens >= 0 AND charged_tokens >= 0",
            name="ck_agent_runs_counters",
        ),
        sa.CheckConstraint("kind IN ('message', 'action')", name="ck_agent_runs_kind"),
    )
    op.create_index(
        "uq_agent_runs_active_session",
        "agent_runs",
        ["session_id"],
        unique=True,
        postgresql_where=_RUNNING,
        sqlite_where=_RUNNING,
    )
    op.create_index(
        "uq_agent_runs_active_user",
        "agent_runs",
        ["tenant_id", "user_id"],
        unique=True,
        postgresql_where=_RUNNING,
        sqlite_where=_RUNNING,
    )
    op.create_index("ix_agent_runs_status_lease", "agent_runs", ["status", "lease_expires_at"])
    op.create_index(
        "ix_agent_runs_user_created", "agent_runs", ["tenant_id", "user_id", "created_at"]
    )

    op.create_table(
        "agent_messages",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), nullable=False),
        sa.Column("session_id", sa.String(36), nullable=False),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("content", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id", "session_id", "run_id"],
            ["agent_runs.tenant_id", "agent_runs.session_id", "agent_runs.id"],
            ondelete="CASCADE",
            name="fk_agent_messages_run",
        ),
        sa.UniqueConstraint("session_id", "sequence", name="uq_agent_messages_sequence"),
        sa.CheckConstraint("sequence > 0", name="ck_agent_messages_sequence"),
        sa.CheckConstraint(
            "role IN ('user', 'assistant', 'notice')", name="ck_agent_messages_role"
        ),
    )
    op.create_index("ix_agent_messages_run", "agent_messages", ["run_id"])

    op.create_table(
        "agent_tool_calls",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), nullable=False),
        sa.Column("session_id", sa.String(36), nullable=False),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("call_id", sa.String(64), nullable=False),
        sa.Column("tool_name", sa.String(64), nullable=False),
        sa.Column("tool_version", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("error_code", sa.String(80), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id", "session_id", "run_id"],
            ["agent_runs.tenant_id", "agent_runs.session_id", "agent_runs.id"],
            ondelete="CASCADE",
            name="fk_agent_tool_calls_run",
        ),
        sa.UniqueConstraint("run_id", "call_id", name="uq_agent_tool_calls_call"),
        sa.CheckConstraint(
            "status IN ('started', 'completed', 'failed', 'cancelled')",
            name="ck_agent_tool_calls_status",
        ),
        sa.CheckConstraint(
            "duration_ms IS NULL OR duration_ms >= 0", name="ck_agent_tool_calls_duration"
        ),
    )

    op.create_table(
        "agent_actions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("session_id", sa.String(36), nullable=False),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("action_type", sa.String(64), nullable=False),
        sa.Column("action_version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("summary", sa.JSON(), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=True),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column(
            "target_policy_id",
            sa.Integer(),
            sa.ForeignKey("policies.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("outcome", sa.JSON(), nullable=True),
        sa.Column("error_code", sa.String(80), nullable=True),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(), nullable=True),
        sa.Column("executed_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(
            ["tenant_id", "user_id", "session_id"],
            ["agent_sessions.tenant_id", "agent_sessions.user_id", "agent_sessions.id"],
            ondelete="CASCADE",
            name="fk_agent_actions_session_owner",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'executing', 'executed', 'failed', 'expired', 'cancelled')",
            name="ck_agent_actions_status",
        ),
        sa.CheckConstraint("action_version > 0", name="ck_agent_actions_version"),
    )
    op.create_index(
        "ix_agent_actions_owner_status",
        "agent_actions",
        ["tenant_id", "user_id", "session_id", "status"],
    )
    op.create_index("ix_agent_actions_status_expiry", "agent_actions", ["status", "expires_at"])
    op.create_index("ix_agent_actions_run", "agent_actions", ["run_id"])

    budgets = op.create_table(
        "agent_budgets",
        sa.Column("tenant_id", sa.Integer(), primary_key=True),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("charged_tokens", sa.Integer(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint("charged_tokens >= 0 AND version > 0", name="ck_agent_budgets_counters"),
    )
    # The deployment is single-tenant today; the store also creates a missing row.
    op.execute(
        budgets.insert().values(
            tenant_id=1, day=sa.func.current_date(), charged_tokens=0, version=1
        )
    )


def downgrade() -> None:
    op.drop_table("agent_budgets")
    op.drop_index("ix_agent_actions_run", table_name="agent_actions")
    op.drop_index("ix_agent_actions_status_expiry", table_name="agent_actions")
    op.drop_index("ix_agent_actions_owner_status", table_name="agent_actions")
    op.drop_table("agent_actions")
    op.drop_table("agent_tool_calls")
    op.drop_index("ix_agent_messages_run", table_name="agent_messages")
    op.drop_table("agent_messages")
    op.drop_index("ix_agent_runs_user_created", table_name="agent_runs")
    op.drop_index("ix_agent_runs_status_lease", table_name="agent_runs")
    op.drop_index("uq_agent_runs_active_user", table_name="agent_runs")
    op.drop_index("uq_agent_runs_active_session", table_name="agent_runs")
    op.drop_table("agent_runs")
    op.drop_index("ix_agent_sessions_owner_updated", table_name="agent_sessions")
    op.drop_table("agent_sessions")
