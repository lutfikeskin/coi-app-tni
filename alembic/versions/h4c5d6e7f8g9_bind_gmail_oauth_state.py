"""bind Gmail OAuth state to app user and web session

Revision ID: h4c5d6e7f8g9
Revises: g3b4c5d6e7f8
Create Date: 2026-07-13
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "h4c5d6e7f8g9"
down_revision: Union[str, Sequence[str], None] = "g3b4c5d6e7f8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("oauth_states", schema=None) as batch_op:
        batch_op.add_column(sa.Column("app_user_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("web_session_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key(
            "fk_oauth_states_app_user_id",
            "app_users",
            ["app_user_id"],
            ["id"],
            ondelete="CASCADE",
        )
        batch_op.create_foreign_key(
            "fk_oauth_states_web_session_id",
            "web_sessions",
            ["web_session_id"],
            ["id"],
            ondelete="CASCADE",
        )
        batch_op.create_index("ix_oauth_states_app_user_id", ["app_user_id"])
        batch_op.create_index("ix_oauth_states_web_session_id", ["web_session_id"])


def downgrade() -> None:
    with op.batch_alter_table("oauth_states", schema=None) as batch_op:
        batch_op.drop_index("ix_oauth_states_web_session_id")
        batch_op.drop_index("ix_oauth_states_app_user_id")
        batch_op.drop_constraint("fk_oauth_states_web_session_id", type_="foreignkey")
        batch_op.drop_constraint("fk_oauth_states_app_user_id", type_="foreignkey")
        batch_op.drop_column("web_session_id")
        batch_op.drop_column("app_user_id")
