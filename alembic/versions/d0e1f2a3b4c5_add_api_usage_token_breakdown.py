"""persist cached and total API token counts

Revision ID: d0e1f2a3b4c5
Revises: c9f0a1b2d3e4
Create Date: 2026-07-09
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d0e1f2a3b4c5"
down_revision: Union[str, Sequence[str], None] = "c9f0a1b2d3e4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    columns = {column["name"] for column in sa.inspect(bind).get_columns("api_usage")}
    with op.batch_alter_table("api_usage", schema=None) as batch_op:
        if "cached_input_tokens" not in columns:
            batch_op.add_column(sa.Column("cached_input_tokens", sa.Integer(), nullable=True))
        if "total_tokens" not in columns:
            batch_op.add_column(sa.Column("total_tokens", sa.Integer(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    columns = {column["name"] for column in sa.inspect(bind).get_columns("api_usage")}
    with op.batch_alter_table("api_usage", schema=None) as batch_op:
        if "total_tokens" in columns:
            batch_op.drop_column("total_tokens")
        if "cached_input_tokens" in columns:
            batch_op.drop_column("cached_input_tokens")
