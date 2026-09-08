"""backfill unknown policy type to commercial auto

Revision ID: r3s4t5u6v7w8
Revises: q2r3s4t5u6v7
Create Date: 2026-09-08

TNI's book is commercial. Classifier `unknown` was persisted as the product type.
This does not invent coverages; it replaces an unset product label.
"""

from typing import Sequence, Union

from alembic import op


revision: str = "r3s4t5u6v7w8"
down_revision: Union[str, Sequence[str], None] = "q2r3s4t5u6v7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE policies
        SET policy_type = 'commercial_auto'
        WHERE policy_type IS NULL
           OR lower(trim(policy_type)) IN ('', 'unknown')
        """
    )
    op.execute(
        """
        UPDATE extraction_runs
        SET resolved_policy_type = 'commercial_auto'
        WHERE lower(trim(resolved_policy_type)) = 'unknown'
        """
    )


def downgrade() -> None:
    # Data backfill is not reversible without a prior snapshot.
    pass
