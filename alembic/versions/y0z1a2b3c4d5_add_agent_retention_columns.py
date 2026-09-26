"""add assistant title timestamps and a run creation index for retention

Revision ID: y0z1a2b3c4d5
Revises: x9y0z1a2b3c4
"""

import sqlalchemy as sa

from alembic import op

revision = "y0z1a2b3c4d5"
down_revision = "x9y0z1a2b3c4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A conversation title is content (it is usually the first message), so it
    # expires from the time it was set. Existing titles date from creation.
    with op.batch_alter_table("agent_sessions") as batch_op:
        batch_op.add_column(sa.Column("title_set_at", sa.DateTime(), nullable=True))
    op.execute("UPDATE agent_sessions SET title_set_at = created_at WHERE title IS NOT NULL")
    op.create_index("ix_agent_runs_created", "agent_runs", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_agent_runs_created", table_name="agent_runs")
    with op.batch_alter_table("agent_sessions") as batch_op:
        batch_op.drop_column("title_set_at")
