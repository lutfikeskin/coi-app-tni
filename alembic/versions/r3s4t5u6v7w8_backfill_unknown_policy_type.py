"""backfill unknown policy type to commercial auto

Revision ID: r3s4t5u6v7w8
Revises: q2r3s4t5u6v7
Create Date: 2026-09-08

Rewrite only the classifier token `unknown` that this bug persisted.
Leave NULL and blank policy_type values alone; those are unresolved
source-neutral labels, not proven commercial auto records.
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
        WHERE lower(trim(policy_type)) = 'unknown'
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
