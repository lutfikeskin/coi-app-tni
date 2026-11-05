"""add the Bitrix chat bot: account links, inbox, poller state, conversation channel

Revision ID: f7a8b9c0d1e2
Revises: e6f7a8b9c0d1
Create Date: 2026-10-20

Staff can ask the in-app assistant questions from a one-on-one Bitrix chat.
bitrix_bot_links records which TNI Ops user each Bitrix user is (made with a
one-time code); bitrix_bot_inbox holds received Bitrix events until they are
answered; bitrix_bot_state holds the event offset and the single poller's
lease; bitrix_bot_conversations holds the assistant conversation each linked
person continues in each Bitrix chat. agent_sessions.channel marks conversations held in Bitrix; existing
conversations are web conversations.
"""

import sqlalchemy as sa

from alembic import op

revision = "f7a8b9c0d1e2"
down_revision = "e6f7a8b9c0d1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("agent_sessions") as batch_op:
        batch_op.add_column(
            sa.Column("channel", sa.String(length=16), nullable=False, server_default="web")
        )
        batch_op.create_check_constraint(
            "ck_agent_sessions_channel", "channel IN ('web', 'bitrix')"
        )

    op.create_table(
        "bitrix_bot_links",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), nullable=False),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("app_users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("bitrix_user_id", sa.String(length=32), nullable=True),
        sa.Column("code_hash", sa.String(length=64), nullable=True),
        sa.Column("code_expires_at", sa.DateTime(), nullable=True),
        sa.Column("linked_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("tenant_id", "user_id", name="uq_bitrix_bot_links_user"),
        sa.CheckConstraint("tenant_id > 0", name="ck_bitrix_bot_links_tenant"),
        sa.CheckConstraint(
            "(code_hash IS NULL) = (code_expires_at IS NULL)", name="ck_bitrix_bot_links_code"
        ),
    )
    op.create_index(
        "uq_bitrix_bot_links_bitrix_user",
        "bitrix_bot_links",
        ["tenant_id", "bitrix_user_id"],
        unique=True,
        postgresql_where=sa.text("bitrix_user_id IS NOT NULL"),
        sqlite_where=sa.text("bitrix_user_id IS NOT NULL"),
    )
    op.create_index(
        "uq_bitrix_bot_links_code",
        "bitrix_bot_links",
        ["code_hash"],
        unique=True,
        postgresql_where=sa.text("code_hash IS NOT NULL"),
        sqlite_where=sa.text("code_hash IS NOT NULL"),
    )

    op.create_table(
        "bitrix_bot_conversations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), nullable=False),
        sa.Column(
            "link_id",
            sa.Integer(),
            sa.ForeignKey("bitrix_bot_links.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("dialog_id", sa.String(length=32), nullable=False),
        sa.Column(
            "agent_session_id",
            sa.String(length=36),
            sa.ForeignKey("agent_sessions.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("last_message_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("link_id", "dialog_id", name="uq_bitrix_bot_conversations_dialog"),
        sa.CheckConstraint("tenant_id > 0", name="ck_bitrix_bot_conversations_tenant"),
    )

    op.create_table(
        "bitrix_bot_inbox",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), nullable=False),
        sa.Column("bitrix_event_id", sa.String(length=32), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("bitrix_message_id", sa.String(length=32), nullable=True),
        sa.Column("dialog_id", sa.String(length=32), nullable=False),
        sa.Column("bitrix_user_id", sa.String(length=32), nullable=False),
        sa.Column("is_private", sa.Boolean(), nullable=False),
        sa.Column("text", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("lease_expires_at", sa.DateTime(), nullable=True),
        sa.Column("run_id", sa.String(length=36), nullable=True),
        sa.Column("error_code", sa.String(length=80), nullable=True),
        sa.Column("received_at", sa.DateTime(), nullable=False),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("tenant_id", "bitrix_event_id", name="uq_bitrix_bot_inbox_event"),
        sa.CheckConstraint("kind IN ('message', 'join')", name="ck_bitrix_bot_inbox_kind"),
        sa.CheckConstraint(
            "status IN ('pending', 'processing', 'answered', 'ignored', 'failed')",
            name="ck_bitrix_bot_inbox_status",
        ),
        sa.CheckConstraint("attempts >= 0", name="ck_bitrix_bot_inbox_attempts"),
    )
    op.create_index(
        "ix_bitrix_bot_inbox_status_received", "bitrix_bot_inbox", ["status", "received_at"]
    )
    op.create_index(
        "ix_bitrix_bot_inbox_sender_received",
        "bitrix_bot_inbox",
        ["tenant_id", "bitrix_user_id", "received_at"],
    )

    op.create_table(
        "bitrix_bot_state",
        sa.Column("tenant_id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("bot_id", sa.Integer(), nullable=True),
        sa.Column("next_offset", sa.String(length=64), nullable=True),
        sa.Column("lease_owner", sa.String(length=128), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(), nullable=True),
        sa.Column("last_poll_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("bitrix_bot_state")
    op.drop_index("ix_bitrix_bot_inbox_sender_received", table_name="bitrix_bot_inbox")
    op.drop_index("ix_bitrix_bot_inbox_status_received", table_name="bitrix_bot_inbox")
    op.drop_table("bitrix_bot_inbox")
    op.drop_table("bitrix_bot_conversations")
    op.drop_index("uq_bitrix_bot_links_code", table_name="bitrix_bot_links")
    op.drop_index("uq_bitrix_bot_links_bitrix_user", table_name="bitrix_bot_links")
    op.drop_table("bitrix_bot_links")
    with op.batch_alter_table("agent_sessions") as batch_op:
        batch_op.drop_constraint("ck_agent_sessions_channel", type_="check")
        batch_op.drop_column("channel")
