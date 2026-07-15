"""index policy expiration date

Revision ID: i5d6e7f8g9h0
Revises: h4c5d6e7f8g9
Create Date: 2026-07-14
"""

from typing import Sequence, Union

from alembic import op


revision: str = "i5d6e7f8g9h0"
down_revision: Union[str, Sequence[str], None] = "h4c5d6e7f8g9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index(
        "ix_policies_expiration_date",
        "policies",
        ["expiration_date"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_policies_expiration_date", table_name="policies")
