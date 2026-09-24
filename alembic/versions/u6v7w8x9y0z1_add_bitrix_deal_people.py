"""add Bitrix deal contact email, sales manager and responsible agent

Revision ID: u6v7w8x9y0z1
Revises: t5u6v7w8x9y0
"""

import sqlalchemy as sa

from alembic import op

revision = "u6v7w8x9y0z1"
down_revision = "t5u6v7w8x9y0"
branch_labels = None
depends_on = None

_COLUMNS = (
    "bitrix_contact_email",
    "bitrix_sales_manager_name",
    "bitrix_responsible_agent_name",
)


def upgrade() -> None:
    with op.batch_alter_table("policies") as batch_op:
        for column in _COLUMNS:
            batch_op.add_column(sa.Column(column, sa.String(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("policies") as batch_op:
        for column in reversed(_COLUMNS):
            batch_op.drop_column(column)
