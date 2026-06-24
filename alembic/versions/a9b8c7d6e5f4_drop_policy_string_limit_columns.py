"""drop legacy policy string limit columns

Revision ID: a9b8c7d6e5f4
Revises: a4c9e1f7b2d6
Create Date: 2026-06-24

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision: str = "a9b8c7d6e5f4"
down_revision: Union[str, Sequence[str], None] = "a4c9e1f7b2d6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LEGACY_LIMIT_COLUMNS = (
    "liability_limit",
    "cargo_limit",
    "cargo_deductible",
    "general_liability_limit",
    "um_uim_limit",
    "med_pay_limit",
    "pip_limit",
    "comp_deductible",
    "coll_deductible",
)


def upgrade() -> None:
    bind = op.get_bind()
    insp = inspect(bind)
    if "policies" not in insp.get_table_names():
        return
    existing = {c["name"] for c in insp.get_columns("policies")}
    to_drop = [col for col in LEGACY_LIMIT_COLUMNS if col in existing]
    if not to_drop:
        return
    with op.batch_alter_table("policies", schema=None) as batch_op:
        for col in to_drop:
            batch_op.drop_column(col)


def downgrade() -> None:
    with op.batch_alter_table("policies", schema=None) as batch_op:
        batch_op.add_column(sa.Column("liability_limit", sa.String(), nullable=True))
        batch_op.add_column(sa.Column("cargo_limit", sa.String(), nullable=True))
        batch_op.add_column(sa.Column("cargo_deductible", sa.String(), nullable=True))
        batch_op.add_column(sa.Column("general_liability_limit", sa.String(), nullable=True))
        batch_op.add_column(sa.Column("um_uim_limit", sa.String(), nullable=True))
        batch_op.add_column(sa.Column("med_pay_limit", sa.String(), nullable=True))
        batch_op.add_column(sa.Column("pip_limit", sa.String(), nullable=True))
        batch_op.add_column(sa.Column("comp_deductible", sa.String(), nullable=True))
        batch_op.add_column(sa.Column("coll_deductible", sa.String(), nullable=True))
