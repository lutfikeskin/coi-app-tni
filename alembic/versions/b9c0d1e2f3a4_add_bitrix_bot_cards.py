"""track Bitrix confirmation card message ids per agent action

Revision ID: b9c0d1e2f3a4
Revises: a8b9c0d1e2f3
Create Date: 2026-11-24

Each confirmation card the bot posts in Bitrix carries a Bitrix message id.
Storing ``(tenant_id, action_id, dialog_id, bitrix_message_id)`` in
``bitrix_bot_cards`` lets the bot edit the card to remove its keyboard and
record the final outcome once the action is confirmed, refused, expired or
replaced, while keeping ``agent_actions`` channel-neutral.
"""

import sqlalchemy as sa

from alembic import op

revision = "b9c0d1e2f3a4"
down_revision = "a8b9c0d1e2f3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("agent_actions") as batch_op:
        batch_op.create_unique_constraint("uq_agent_actions_tenant_id", ["tenant_id", "id"])

    op.create_table(
        "bitrix_bot_cards",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), nullable=False),
        sa.Column("action_id", sa.String(length=36), nullable=False),
        sa.Column("dialog_id", sa.String(length=32), nullable=False),
        sa.Column("bitrix_message_id", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id", "action_id"],
            ["agent_actions.tenant_id", "agent_actions.id"],
            ondelete="CASCADE",
            name="fk_bitrix_bot_cards_action",
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "action_id",
            "bitrix_message_id",
            name="uq_bitrix_bot_cards_action_message",
        ),
        sa.CheckConstraint("tenant_id > 0", name="ck_bitrix_bot_cards_tenant"),
        sa.CheckConstraint("bitrix_message_id > 0", name="ck_bitrix_bot_cards_message_id"),
    )
    op.create_index(
        "ix_bitrix_bot_cards_tenant_action",
        "bitrix_bot_cards",
        ["tenant_id", "action_id"],
    )
    op.create_index("ix_bitrix_bot_cards_created", "bitrix_bot_cards", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_bitrix_bot_cards_created", table_name="bitrix_bot_cards")
    op.drop_index("ix_bitrix_bot_cards_tenant_action", table_name="bitrix_bot_cards")
    op.drop_table("bitrix_bot_cards")
    with op.batch_alter_table("agent_actions") as batch_op:
        batch_op.drop_constraint("uq_agent_actions_tenant_id", type_="unique")
