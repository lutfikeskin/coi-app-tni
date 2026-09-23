"""add COI email operation CC recipients

Revision ID: t5u6v7w8x9y0
Revises: s4t5u6v7w8x9
"""

import sqlalchemy as sa

from alembic import op

revision = "t5u6v7w8x9y0"
down_revision = "s4t5u6v7w8x9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("coi_email_operations") as batch_op:
        batch_op.add_column(
            sa.Column(
                "cc_recipients_json",
                sa.JSON(),
                nullable=False,
                server_default=sa.text("'[]'"),
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("coi_email_operations") as batch_op:
        batch_op.drop_column("cc_recipients_json")
