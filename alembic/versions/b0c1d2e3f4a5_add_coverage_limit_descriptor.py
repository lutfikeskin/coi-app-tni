"""add limit_descriptor to coverages

Revision ID: b0c1d2e3f4a5
Revises: a9b8c7d6e5f4
Create Date: 2026-06-24

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision: str = "b0c1d2e3f4a5"
down_revision: Union[str, Sequence[str], None] = "a9b8c7d6e5f4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = inspect(bind)
    if "coverages" not in insp.get_table_names():
        return
    columns = {c["name"] for c in insp.get_columns("coverages")}
    if "limit_descriptor" not in columns:
        with op.batch_alter_table("coverages", schema=None) as batch_op:
            batch_op.add_column(sa.Column("limit_descriptor", sa.String(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    insp = inspect(bind)
    if "coverages" not in insp.get_table_names():
        return
    columns = {c["name"] for c in insp.get_columns("coverages")}
    if "limit_descriptor" in columns:
        with op.batch_alter_table("coverages", schema=None) as batch_op:
            batch_op.drop_column("limit_descriptor")
