"""Bitrix chat bot persistence: account links, received messages, poller state.

The bot answers staff in Bitrix with the in-app assistant. These tables hold
who is linked to whom, what Bitrix delivered and whether it was answered, and
where the poller is in Bitrix's event queue, and which assistant conversation
each person continues in each Bitrix chat. Conversations themselves stay in the
assistant tables (``agent_sessions`` with ``channel = 'bitrix'``).
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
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
    true,
)

from core.database import Base

INBOX_STATUSES = ("pending", "processing", "answered", "ignored", "failed")


class BitrixBotLink(Base):
    """One TNI Ops user's link to one Bitrix user, made with a one-time code.

    A row with a code and no ``bitrix_user_id`` is a link waiting for its code.
    """

    __tablename__ = "bitrix_bot_links"
    __table_args__ = (
        UniqueConstraint("tenant_id", "user_id", name="uq_bitrix_bot_links_user"),
        Index(
            "uq_bitrix_bot_links_bitrix_user",
            "tenant_id",
            "bitrix_user_id",
            unique=True,
            postgresql_where=text("bitrix_user_id IS NOT NULL"),
            sqlite_where=text("bitrix_user_id IS NOT NULL"),
        ),
        Index(
            "uq_bitrix_bot_links_code",
            "code_hash",
            unique=True,
            postgresql_where=text("code_hash IS NOT NULL"),
            sqlite_where=text("code_hash IS NOT NULL"),
        ),
        CheckConstraint("tenant_id > 0", name="ck_bitrix_bot_links_tenant"),
        CheckConstraint(
            "(code_hash IS NULL) = (code_expires_at IS NULL)", name="ck_bitrix_bot_links_code"
        ),
        CheckConstraint(
            "summary_profile IS NULL OR summary_profile IN ('none', 'agent_manager', 'full')",
            name="ck_bitrix_bot_links_summary_profile",
        ),
    )

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1)
    user_id = Column(Integer, ForeignKey("app_users.id", ondelete="CASCADE"), nullable=False)
    bitrix_user_id = Column(String(32), nullable=True)
    code_hash = Column(String(64), nullable=True)
    code_expires_at = Column(DateTime, nullable=True)
    linked_at = Column(DateTime, nullable=True)
    # The daily summary this person gets (none, agent_manager, full); NULL keeps
    # the default: full for admins, none for everyone else.
    summary_profile = Column(String(16), nullable=True)
    # The US Eastern day the bot last sent them the weekday morning summary.
    summary_posted_on = Column(Date, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class BitrixBotConversation(Base):
    """The assistant conversation one linked person continues in one Bitrix chat.

    A person has one row for their one-on-one chat with the bot and one per group
    chat where they asked it something, so group questions never land in the
    private conversation. The assistant store only opens ``agent_session_id`` for
    the link's own tenant and user.
    """

    __tablename__ = "bitrix_bot_conversations"
    __table_args__ = (
        UniqueConstraint("link_id", "dialog_id", name="uq_bitrix_bot_conversations_dialog"),
        CheckConstraint("tenant_id > 0", name="ck_bitrix_bot_conversations_tenant"),
    )

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1)
    link_id = Column(Integer, ForeignKey("bitrix_bot_links.id", ondelete="CASCADE"), nullable=False)
    dialog_id = Column(String(32), nullable=False)
    agent_session_id = Column(
        String(36), ForeignKey("agent_sessions.id", ondelete="SET NULL"), nullable=True
    )
    last_message_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class BitrixBotInbox(Base):
    """One Bitrix event waiting to be answered, or the record that it was.

    The text is erased when the row is finished; the assistant tables keep the
    conversation under their own retention.
    """

    __tablename__ = "bitrix_bot_inbox"
    __table_args__ = (
        UniqueConstraint("tenant_id", "bitrix_event_id", name="uq_bitrix_bot_inbox_event"),
        CheckConstraint("kind IN ('message', 'join')", name="ck_bitrix_bot_inbox_kind"),
        CheckConstraint(
            "status IN ('pending', 'processing', 'answered', 'ignored', 'failed')",
            name="ck_bitrix_bot_inbox_status",
        ),
        CheckConstraint("attempts >= 0", name="ck_bitrix_bot_inbox_attempts"),
        Index("ix_bitrix_bot_inbox_status_received", "status", "received_at"),
        Index("ix_bitrix_bot_inbox_sender_received", "tenant_id", "bitrix_user_id", "received_at"),
    )

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1)
    bitrix_event_id = Column(String(32), nullable=False)
    kind = Column(String(16), nullable=False)
    bitrix_message_id = Column(String(32), nullable=True)
    dialog_id = Column(String(32), nullable=False)
    bitrix_user_id = Column(String(32), nullable=False)
    is_private = Column(Boolean, nullable=False, default=False)
    text = Column(Text, nullable=True)
    status = Column(String(16), nullable=False, default="pending")
    attempts = Column(Integer, nullable=False, default=0)
    lease_expires_at = Column(DateTime, nullable=True)
    run_id = Column(String(36), nullable=True)
    error_code = Column(String(80), nullable=True)
    received_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    finished_at = Column(DateTime, nullable=True)


class BitrixBotState(Base):
    """Per tenant: the Bitrix event offset, the single poller's lease, and the
    admins' switch for the weekday morning summary."""

    __tablename__ = "bitrix_bot_state"

    tenant_id = Column(Integer, primary_key=True, autoincrement=False)
    bot_id = Column(Integer, nullable=True)
    next_offset = Column(String(64), nullable=True)
    lease_owner = Column(String(128), nullable=True)
    lease_expires_at = Column(DateTime, nullable=True)
    last_poll_at = Column(DateTime, nullable=True)
    summary_post_enabled = Column(Boolean, nullable=False, default=True, server_default=true())
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class BitrixBotCard(Base):
    """A confirmation card message the bot posted in Bitrix for an ``AgentAction``.

    Kept so the bot can remove the card's keyboard and append its final outcome
    once the action is confirmed, refused, expired or replaced.
    """

    __tablename__ = "bitrix_bot_cards"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "action_id"],
            ["agent_actions.tenant_id", "agent_actions.id"],
            ondelete="CASCADE",
            name="fk_bitrix_bot_cards_action",
        ),
        UniqueConstraint(
            "tenant_id",
            "action_id",
            "bitrix_message_id",
            name="uq_bitrix_bot_cards_action_message",
        ),
        CheckConstraint("tenant_id > 0", name="ck_bitrix_bot_cards_tenant"),
        CheckConstraint("bitrix_message_id > 0", name="ck_bitrix_bot_cards_message_id"),
        Index("ix_bitrix_bot_cards_tenant_action", "tenant_id", "action_id"),
        Index("ix_bitrix_bot_cards_created", "created_at"),
    )

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1)
    action_id = Column(String(36), nullable=False)
    dialog_id = Column(String(32), nullable=False)
    bitrix_message_id = Column(BigInteger, nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
