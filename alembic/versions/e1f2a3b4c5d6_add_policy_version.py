"""add optimistic concurrency version to policies

Revision ID: e1f2a3b4c5d6
Revises: d0e1f2a3b4c5
Create Date: 2026-07-13
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e1f2a3b4c5d6"
down_revision: Union[str, Sequence[str], None] = "d0e1f2a3b4c5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    columns = {column["name"]: column for column in sa.inspect(bind).get_columns("policies")}
    if "version" not in columns:
        with op.batch_alter_table("policies", schema=None) as batch_op:
            batch_op.add_column(
                sa.Column(
                    "version",
                    sa.Integer(),
                    nullable=False,
                    server_default=sa.text("1"),
                )
            )
        return

    op.execute(sa.text("UPDATE policies SET version = 1 WHERE version IS NULL"))
    if columns["version"].get("nullable", True):
        with op.batch_alter_table("policies", schema=None) as batch_op:
            batch_op.alter_column(
                "version",
                existing_type=sa.Integer(),
                nullable=False,
                server_default=sa.text("1"),
            )


def downgrade() -> None:
    bind = op.get_bind()
    columns = {column["name"] for column in sa.inspect(bind).get_columns("policies")}
    if "version" in columns:
        with op.batch_alter_table("policies", schema=None) as batch_op:
            batch_op.drop_column("version")
