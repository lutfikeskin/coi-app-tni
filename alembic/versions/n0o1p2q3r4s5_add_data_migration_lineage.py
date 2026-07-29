"""add data migration lineage

Revision ID: n0o1p2q3r4s5
Revises: m9n0o1p2q3r4
Create Date: 2026-07-29
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "n0o1p2q3r4s5"
down_revision: Union[str, Sequence[str], None] = "m9n0o1p2q3r4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "data_migration_runs",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("source_sha256", sa.String(length=64), nullable=False),
        sa.Column("source_format", sa.String(length=64), nullable=False),
        sa.Column("source_schema", sa.String(length=64), nullable=True),
        sa.Column("target_revision", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("report_json", sa.JSON(), nullable=False),
        sa.UniqueConstraint(
            "source_sha256",
            "target_revision",
            name="uq_data_migration_source_revision",
        ),
    )
    op.create_index(
        "ix_data_migration_runs_source_sha256",
        "data_migration_runs",
        ["source_sha256"],
    )
    op.create_index(
        "ix_data_migration_runs_status",
        "data_migration_runs",
        ["status"],
    )
    op.create_table(
        "data_migration_row_maps",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "run_id",
            sa.String(length=36),
            sa.ForeignKey("data_migration_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("source_table", sa.String(length=100), nullable=False),
        sa.Column("source_id", sa.String(length=100), nullable=False),
        sa.Column("target_table", sa.String(length=100), nullable=True),
        sa.Column("target_id", sa.String(length=100), nullable=True),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.UniqueConstraint(
            "run_id",
            "source_table",
            "source_id",
            name="uq_data_migration_source_row",
        ),
    )
    op.create_index(
        "ix_data_migration_row_maps_run_id",
        "data_migration_row_maps",
        ["run_id"],
    )
    op.create_index(
        "ix_data_migration_row_target",
        "data_migration_row_maps",
        ["target_table", "target_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_data_migration_row_target", table_name="data_migration_row_maps")
    op.drop_index("ix_data_migration_row_maps_run_id", table_name="data_migration_row_maps")
    op.drop_table("data_migration_row_maps")
    op.drop_index("ix_data_migration_runs_status", table_name="data_migration_runs")
    op.drop_index("ix_data_migration_runs_source_sha256", table_name="data_migration_runs")
    op.drop_table("data_migration_runs")
