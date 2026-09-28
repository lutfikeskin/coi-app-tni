"""add answer feedback to assistant runs

Revision ID: x9y0z1a2b3c4
Revises: w8x9y0z1a2b3
"""

import sqlalchemy as sa

from alembic import op

revision = "x9y0z1a2b3c4"
down_revision = "w8x9y0z1a2b3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("agent_runs") as batch_op:
        batch_op.add_column(sa.Column("feedback", sa.String(8), nullable=True))
        batch_op.add_column(sa.Column("feedback_comment", sa.String(500), nullable=True))
        batch_op.add_column(sa.Column("feedback_at", sa.DateTime(), nullable=True))
        batch_op.create_check_constraint(
            "ck_agent_runs_feedback", "feedback IS NULL OR feedback IN ('up', 'down')"
        )


def downgrade() -> None:
    with op.batch_alter_table("agent_runs") as batch_op:
        batch_op.drop_constraint("ck_agent_runs_feedback", type_="check")
        batch_op.drop_column("feedback_at")
        batch_op.drop_column("feedback_comment")
        batch_op.drop_column("feedback")
