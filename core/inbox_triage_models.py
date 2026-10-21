"""Inbox triage persistence: the shared mailbox grant and one row per checked email.

Shadow mode only. These rows record what the triage pipeline concluded about
each email and what a reviewer said about it. The email body is never stored;
the review page links to the message in Gmail instead.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
)

from core.database import Base

MESSAGE_STATUSES = ("pending", "done", "failed")
DECISIONS = ("coi", "review", "not_coi")
CLASSIFIERS = ("jev", "gemini")
MATCH_STATUSES = ("policy_number", "name", "ambiguous", "not_found", "no_details")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(value) for value in values)})"


class InboxMailboxCredential(Base):
    """Encrypted read-only Gmail grant for one shared mailbox (sales@)."""

    __tablename__ = "inbox_mailbox_credentials"
    __table_args__ = (
        UniqueConstraint("tenant_id", "mailbox_email", name="uq_inbox_mailbox_credentials_mailbox"),
        CheckConstraint("tenant_id > 0", name="ck_inbox_mailbox_credentials_tenant_positive"),
        Index("ix_inbox_mailbox_credentials_connected_by", "connected_by_user_id"),
    )

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1)
    mailbox_email = Column(String(320), nullable=False)
    google_subject = Column(String(255), nullable=False)
    encrypted_refresh_token = Column(LargeBinary, nullable=False)
    granted_scopes = Column(JSON, nullable=False, default=list)
    connected_by_user_id = Column(
        Integer, ForeignKey("app_users.id", ondelete="SET NULL"), nullable=True
    )
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    last_polled_at = Column(DateTime, nullable=True)
    last_poll_status = Column(String(32), nullable=True)
    invalidated_at = Column(DateTime, nullable=True)
    invalid_reason = Column(String(255), nullable=True)


class InboxTriageMessage(Base):
    """What the shadow pipeline concluded about one inbox email, and the review of it."""

    __tablename__ = "inbox_triage_messages"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "mailbox_email",
            "gmail_message_id",
            name="uq_inbox_triage_messages_message",
        ),
        CheckConstraint("tenant_id > 0", name="ck_inbox_triage_messages_tenant_positive"),
        CheckConstraint(_in("status", MESSAGE_STATUSES), name="ck_inbox_triage_messages_status"),
        CheckConstraint(
            f"decision IS NULL OR {_in('decision', DECISIONS)}",
            name="ck_inbox_triage_messages_decision",
        ),
        CheckConstraint(
            f"classifier IS NULL OR {_in('classifier', CLASSIFIERS)}",
            name="ck_inbox_triage_messages_classifier",
        ),
        CheckConstraint(
            f"match_status IS NULL OR {_in('match_status', MATCH_STATUSES)}",
            name="ck_inbox_triage_messages_match_status",
        ),
        CheckConstraint("attempts >= 0", name="ck_inbox_triage_messages_attempts"),
        CheckConstraint("candidate_count >= 0", name="ck_inbox_triage_messages_candidates"),
        CheckConstraint(
            "urgency_level IS NULL OR urgency_level BETWEEN 0 AND 2",
            name="ck_inbox_triage_messages_urgency",
        ),
        Index("ix_inbox_triage_messages_received", "tenant_id", "received_at"),
        Index("ix_inbox_triage_messages_status", "status"),
        Index("ix_inbox_triage_messages_policy", "matched_policy_id"),
        Index("ix_inbox_triage_messages_reviewer", "reviewed_by_user_id"),
    )

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1)
    mailbox_email = Column(String(320), nullable=False)
    gmail_message_id = Column(String(64), nullable=False)
    gmail_thread_id = Column(String(64), nullable=False)
    received_at = Column(DateTime, nullable=False)
    sender_email = Column(String(320), nullable=False, default="")
    subject = Column(String(300), nullable=False, default="")
    status = Column(String(16), nullable=False, default="pending")
    attempts = Column(Integer, nullable=False, default=0)
    error_code = Column(String(64), nullable=True)

    classifier = Column(String(16), nullable=True)
    coi_probability = Column(Float, nullable=True)
    endorsement_probability = Column(Float, nullable=True)
    automated_probability = Column(Float, nullable=True)
    urgency_level = Column(Integer, nullable=True)
    decision = Column(String(16), nullable=True)

    # Extracted request details (holder, insured, policy number...). Customer data:
    # shown to admins on the review page, never logged.
    details = Column(JSON, nullable=True)
    match_status = Column(String(16), nullable=True)
    matched_policy_id = Column(
        Integer, ForeignKey("policies.id", ondelete="SET NULL"), nullable=True
    )
    candidate_count = Column(Integer, nullable=False, default=0)
    precheck = Column(JSON, nullable=True)

    gate_input_tokens = Column(Integer, nullable=True)
    extract_input_tokens = Column(Integer, nullable=True)
    extract_output_tokens = Column(Integer, nullable=True)

    review_is_coi = Column(Boolean, nullable=True)
    review_details_ok = Column(Boolean, nullable=True)
    reviewed_by_user_id = Column(
        Integer, ForeignKey("app_users.id", ondelete="SET NULL"), nullable=True
    )
    reviewed_at = Column(DateTime, nullable=True)

    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow)
