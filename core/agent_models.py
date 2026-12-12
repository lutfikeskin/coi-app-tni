"""In-app assistant persistence: private conversations, runs and proposals.

Business truth never lives here. These tables record who asked what, how each
run ended, what it cost, and which proposals are waiting for a person.
"""

from __future__ import annotations

from datetime import datetime
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)

from core.database import Base


def new_id() -> str:
    return str(uuid4())


RUN_STATUSES = ("running", "completed", "failed", "cancelled", "interrupted")
ACTION_STATUSES = ("pending", "executing", "executed", "failed", "expired", "cancelled")


class AgentSession(Base):
    __tablename__ = "agent_sessions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "user_id", "id", name="uq_agent_sessions_owner"),
        CheckConstraint("version > 0", name="ck_agent_sessions_version"),
        CheckConstraint("status IN ('active', 'closed')", name="ck_agent_sessions_status"),
        CheckConstraint("channel IN ('web', 'bitrix')", name="ck_agent_sessions_channel"),
        Index("ix_agent_sessions_owner_updated", "tenant_id", "user_id", "updated_at"),
    )

    id = Column(String(36), primary_key=True, default=new_id)
    tenant_id = Column(Integer, nullable=False)
    user_id = Column(Integer, ForeignKey("app_users.id", ondelete="CASCADE"), nullable=False)
    version = Column(Integer, nullable=False, default=1)
    status = Column(String(16), nullable=False, default="active")
    title = Column(String(80), nullable=True)
    # When the title was set; retention erases it as content from that time.
    title_set_at = Column(DateTime, nullable=True)
    model = Column(String(128), nullable=False)
    codec = Column(String(64), nullable=False)
    # Where the conversation is held: the web panel, or a Bitrix chat with the bot.
    channel = Column(String(16), nullable=False, default="web", server_default="web")
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class AgentRun(Base):
    """One accepted user turn and its bounded model and tool work."""

    __tablename__ = "agent_runs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "user_id", "session_id"],
            ["agent_sessions.tenant_id", "agent_sessions.user_id", "agent_sessions.id"],
            ondelete="CASCADE",
            name="fk_agent_runs_session_owner",
        ),
        UniqueConstraint("tenant_id", "session_id", "id", name="uq_agent_runs_scope"),
        UniqueConstraint("session_id", "idempotency_key", name="uq_agent_runs_idempotency"),
        UniqueConstraint("session_id", "turn_number", name="uq_agent_runs_turn"),
        CheckConstraint(
            "status IN ('running', 'completed', 'failed', 'cancelled', 'interrupted')",
            name="ck_agent_runs_status",
        ),
        CheckConstraint(
            "fence > 0 AND turn_number > 0 AND reserved_tokens >= 0 AND charged_tokens >= 0",
            name="ck_agent_runs_counters",
        ),
        CheckConstraint("kind IN ('message', 'action')", name="ck_agent_runs_kind"),
        CheckConstraint(
            "feedback IS NULL OR feedback IN ('up', 'down')", name="ck_agent_runs_feedback"
        ),
        Index(
            "uq_agent_runs_active_session",
            "session_id",
            unique=True,
            postgresql_where=text("status = 'running'"),
            sqlite_where=text("status = 'running'"),
        ),
        Index(
            "uq_agent_runs_active_user",
            "tenant_id",
            "user_id",
            unique=True,
            postgresql_where=text("status = 'running'"),
            sqlite_where=text("status = 'running'"),
        ),
        Index("ix_agent_runs_status_lease", "status", "lease_expires_at"),
        Index("ix_agent_runs_user_created", "tenant_id", "user_id", "created_at"),
        Index("ix_agent_runs_created", "created_at"),  # retention sweeps
    )

    id = Column(String(36), primary_key=True, default=new_id)
    tenant_id = Column(Integer, nullable=False)
    user_id = Column(Integer, nullable=False)
    session_id = Column(String(36), nullable=False)
    turn_number = Column(Integer, nullable=False)
    kind = Column(String(16), nullable=False, default="message")
    idempotency_key = Column(String(64), nullable=False)
    request_digest = Column(String(64), nullable=True)
    status = Column(String(16), nullable=False, default="running")
    fence = Column(Integer, nullable=False, default=1)
    lease_expires_at = Column(DateTime, nullable=False)
    cancel_requested = Column(Boolean, nullable=False, default=False)
    page_context = Column(JSON, nullable=True)
    evidence = Column(JSON, nullable=True)
    codec = Column(String(64), nullable=True)
    native_history = Column(JSON, nullable=True)
    manifest = Column(JSON, nullable=True)
    error_code = Column(String(80), nullable=True)
    reserved_tokens = Column(Integer, nullable=False, default=0)
    charged_tokens = Column(Integer, nullable=False, default=0)
    input_tokens = Column(Integer, nullable=True)
    output_tokens = Column(Integer, nullable=True)
    model_requests = Column(Integer, nullable=False, default=0)
    tool_calls = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    completed_at = Column(DateTime, nullable=True)
    feedback = Column(String(8), nullable=True)
    feedback_comment = Column(String(500), nullable=True)
    feedback_at = Column(DateTime, nullable=True)


class AgentMessage(Base):
    """Display messages. Replay state lives in ``AgentRun.native_history``."""

    __tablename__ = "agent_messages"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "session_id", "run_id"],
            ["agent_runs.tenant_id", "agent_runs.session_id", "agent_runs.id"],
            ondelete="CASCADE",
            name="fk_agent_messages_run",
        ),
        UniqueConstraint("session_id", "sequence", name="uq_agent_messages_sequence"),
        CheckConstraint("sequence > 0", name="ck_agent_messages_sequence"),
        CheckConstraint("role IN ('user', 'assistant', 'notice')", name="ck_agent_messages_role"),
        Index("ix_agent_messages_run", "run_id"),
    )

    id = Column(String(36), primary_key=True, default=new_id)
    tenant_id = Column(Integer, nullable=False)
    session_id = Column(String(36), nullable=False)
    run_id = Column(String(36), nullable=False)
    sequence = Column(Integer, nullable=False)
    role = Column(String(16), nullable=False)
    content = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class AgentToolCall(Base):
    """Safe trace metadata only: no arguments and no results."""

    __tablename__ = "agent_tool_calls"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "session_id", "run_id"],
            ["agent_runs.tenant_id", "agent_runs.session_id", "agent_runs.id"],
            ondelete="CASCADE",
            name="fk_agent_tool_calls_run",
        ),
        UniqueConstraint("run_id", "call_id", name="uq_agent_tool_calls_call"),
        CheckConstraint(
            "status IN ('started', 'completed', 'failed', 'cancelled')",
            name="ck_agent_tool_calls_status",
        ),
        CheckConstraint(
            "duration_ms IS NULL OR duration_ms >= 0", name="ck_agent_tool_calls_duration"
        ),
    )

    id = Column(String(36), primary_key=True, default=new_id)
    tenant_id = Column(Integer, nullable=False)
    session_id = Column(String(36), nullable=False)
    run_id = Column(String(36), nullable=False)
    call_id = Column(String(64), nullable=False)
    tool_name = Column(String(64), nullable=False)
    tool_version = Column(Integer, nullable=True)
    status = Column(String(16), nullable=False)
    duration_ms = Column(Integer, nullable=True)
    error_code = Column(String(80), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class AgentAction(Base):
    """An immutable proposal that a person confirms outside the model."""

    __tablename__ = "agent_actions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "user_id", "session_id"],
            ["agent_sessions.tenant_id", "agent_sessions.user_id", "agent_sessions.id"],
            ondelete="CASCADE",
            name="fk_agent_actions_session_owner",
        ),
        UniqueConstraint("tenant_id", "id", name="uq_agent_actions_tenant_id"),
        CheckConstraint(
            "status IN ('pending', 'executing', 'executed', 'failed', 'expired', 'cancelled')",
            name="ck_agent_actions_status",
        ),
        CheckConstraint("action_version > 0", name="ck_agent_actions_version"),
        Index("ix_agent_actions_owner_status", "tenant_id", "user_id", "session_id", "status"),
        Index("ix_agent_actions_status_expiry", "status", "expires_at"),
        Index("ix_agent_actions_run", "run_id"),
    )

    id = Column(String(36), primary_key=True, default=new_id)
    tenant_id = Column(Integer, nullable=False)
    user_id = Column(Integer, nullable=False)
    session_id = Column(String(36), nullable=False)
    run_id = Column(String(36), nullable=False)
    action_type = Column(String(64), nullable=False)
    action_version = Column(Integer, nullable=False, default=1)
    status = Column(String(16), nullable=False, default="pending")
    summary = Column(JSON, nullable=True)
    payload = Column(JSON, nullable=True)
    fingerprint = Column(String(64), nullable=False)
    target_policy_id = Column(
        Integer, ForeignKey("policies.id", ondelete="SET NULL"), nullable=True
    )
    outcome = Column(JSON, nullable=True)
    error_code = Column(String(80), nullable=True)
    expires_at = Column(DateTime, nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    confirmed_at = Column(DateTime, nullable=True)
    executed_at = Column(DateTime, nullable=True)


class AgentBudget(Base):
    """One row per tenant: serializes admission and reserves daily tokens."""

    __tablename__ = "agent_budgets"
    __table_args__ = (
        CheckConstraint("charged_tokens >= 0 AND version > 0", name="ck_agent_budgets_counters"),
    )

    tenant_id = Column(Integer, primary_key=True)
    day = Column(Date, nullable=False)
    charged_tokens = Column(Integer, nullable=False, default=0)
    version = Column(Integer, nullable=False, default=1)


class AgentSkill(Base):
    """Agency-authored guidance or workflow text the assistant loads by key.

    A skill is data: it cannot add tools, grant capabilities or skip confirmations.
    """

    __tablename__ = "agent_skills"
    __table_args__ = (
        UniqueConstraint("tenant_id", "key", name="uq_agent_skills_key"),
        CheckConstraint("kind IN ('guide', 'workflow')", name="ck_agent_skills_kind"),
        CheckConstraint("status IN ('active', 'disabled')", name="ck_agent_skills_status"),
        CheckConstraint("version > 0", name="ck_agent_skills_version"),
        Index("ix_agent_skills_tenant_status", "tenant_id", "status"),
    )

    id = Column(String(36), primary_key=True, default=new_id)
    tenant_id = Column(Integer, nullable=False)
    key = Column(String(64), nullable=False)
    kind = Column(String(16), nullable=False, default="guide")
    title = Column(String(120), nullable=False)
    description = Column(String(300), nullable=False)
    body = Column(Text, nullable=False)
    status = Column(String(16), nullable=False, default="active")
    version = Column(Integer, nullable=False, default=1)
    content_sha256 = Column(String(64), nullable=False)
    created_by_user_id = Column(
        Integer, ForeignKey("app_users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by_user_id = Column(
        Integer, ForeignKey("app_users.id", ondelete="SET NULL"), nullable=True
    )
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow)
