"""add each linked Bitrix person's daily summary profile, and the morning post switch

Revision ID: a8b9c0d1e2f3
Revises: f7a8b9c0d1e2
Create Date: 2026-10-25

An admin sets, per person on the Bitrix chat page, which daily summary they
get: none, agent_manager (agency intake total, quotes, cancellations and
requests; no sales, premium, team or CCM figures) or full. NULL keeps the
default: full for admins, none for everyone else. summary_posted_on is the US
Eastern day the bot last sent that person the weekday morning summary, so a
restart never sends it twice. bitrix_bot_state.summary_post_enabled is the
admins' switch for that morning post (on until turned off).
"""

import sqlalchemy as sa

from alembic import op

revision = "a8b9c0d1e2f3"
down_revision = "f7a8b9c0d1e2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("bitrix_bot_links") as batch_op:
        batch_op.add_column(sa.Column("summary_profile", sa.String(length=16), nullable=True))
        batch_op.add_column(sa.Column("summary_posted_on", sa.Date(), nullable=True))
        batch_op.create_check_constraint(
            "ck_bitrix_bot_links_summary_profile",
            "summary_profile IS NULL OR summary_profile IN ('none', 'agent_manager', 'full')",
        )
    with op.batch_alter_table("bitrix_bot_state") as batch_op:
        batch_op.add_column(
            sa.Column(
                "summary_post_enabled", sa.Boolean(), nullable=False, server_default=sa.true()
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("bitrix_bot_state") as batch_op:
        batch_op.drop_column("summary_post_enabled")
    with op.batch_alter_table("bitrix_bot_links") as batch_op:
        batch_op.drop_constraint("ck_bitrix_bot_links_summary_profile", type_="check")
        batch_op.drop_column("summary_posted_on")
        batch_op.drop_column("summary_profile")
