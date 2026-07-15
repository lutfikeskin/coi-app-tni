"""add optimistic concurrency version to customers

Revision ID: k7f8g9h0i1j2
Revises: j6e7f8g9h0i1
Create Date: 2026-07-15
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "k7f8g9h0i1j2"
down_revision: Union[str, Sequence[str], None] = "j6e7f8g9h0i1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    columns = {column["name"]: column for column in sa.inspect(bind).get_columns("customers")}
    if "version" not in columns:
        with op.batch_alter_table("customers", schema=None) as batch_op:
            batch_op.add_column(
                sa.Column(
                    "version",
                    sa.Integer(),
                    nullable=False,
                    server_default=sa.text("1"),
                )
            )
        return

    op.execute(sa.text("UPDATE customers SET version = 1 WHERE version IS NULL"))
    if columns["version"].get("nullable", True):
        with op.batch_alter_table("customers", schema=None) as batch_op:
            batch_op.alter_column(
                "version",
                existing_type=sa.Integer(),
                nullable=False,
                server_default=sa.text("1"),
            )


def downgrade() -> None:
    bind = op.get_bind()
    columns = {column["name"] for column in sa.inspect(bind).get_columns("customers")}
    if "version" in columns:
        with op.batch_alter_table("customers", schema=None) as batch_op:
            batch_op.drop_column("version")
