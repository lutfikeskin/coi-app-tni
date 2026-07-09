"""add durable extraction runs and field run linkage

Revision ID: c9f0a1b2d3e4
Revises: b6c7d8e9f0a1
Create Date: 2026-07-09
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c9f0a1b2d3e4"
down_revision: Union[str, Sequence[str], None] = "b6c7d8e9f0a1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())
    if "extraction_runs" not in tables:
        op.create_table(
            "extraction_runs",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("tenant_id", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("correlation_id", sa.String(), nullable=False),
            sa.Column("document_sha256", sa.String(), nullable=False),
            sa.Column("requested_policy_type", sa.String(), nullable=True),
            sa.Column("resolved_policy_type", sa.String(), nullable=True),
            sa.Column("document_type", sa.String(), nullable=True),
            sa.Column("extraction_goal", sa.String(), nullable=True),
            sa.Column("routing_source", sa.String(), nullable=True),
            sa.Column("source", sa.String(), nullable=True),
            sa.Column("status", sa.String(), nullable=False, server_default="started"),
            sa.Column("contract_version", sa.String(), nullable=True),
            sa.Column("routing_model", sa.String(), nullable=True),
            sa.Column("extraction_model", sa.String(), nullable=True),
            sa.Column("config_fingerprint", sa.String(), nullable=True),
            sa.Column("started_at", sa.DateTime(), nullable=False),
            sa.Column("completed_at", sa.DateTime(), nullable=True),
            sa.Column("duration_ms", sa.Integer(), nullable=True),
            sa.Column("input_tokens", sa.Integer(), nullable=True),
            sa.Column("cached_input_tokens", sa.Integer(), nullable=True),
            sa.Column("output_tokens", sa.Integer(), nullable=True),
            sa.Column("total_tokens", sa.Integer(), nullable=True),
            sa.Column("cost", sa.Float(), nullable=True),
            sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("error_class", sa.String(), nullable=True),
            sa.Column("steps_json", sa.JSON(), nullable=True),
            sa.Column("quality_flags_json", sa.JSON(), nullable=True),
            sa.Column("document_id", sa.Integer(), nullable=True),
            sa.Column("policy_id", sa.Integer(), nullable=True),
            sa.ForeignKeyConstraint(["document_id"], ["documents.id"]),
            sa.ForeignKeyConstraint(["policy_id"], ["policies.id"]),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("correlation_id"),
        )

    inspector = sa.inspect(bind)
    run_indexes = {index["name"] for index in inspector.get_indexes("extraction_runs")}
    for name, columns in (
        ("ix_extraction_runs_document_status", ["document_sha256", "status"]),
        ("ix_extraction_runs_completed_status", ["completed_at", "status"]),
        ("ix_extraction_runs_document_id", ["document_id"]),
        ("ix_extraction_runs_policy_id", ["policy_id"]),
    ):
        if name not in run_indexes:
            op.create_index(name, "extraction_runs", columns)

    field_columns = {column["name"] for column in inspector.get_columns("extracted_fields")}
    field_indexes = {index["name"] for index in inspector.get_indexes("extracted_fields")}
    has_run_fk = any(
        fk.get("constrained_columns") == ["extraction_run_id"]
        for fk in inspector.get_foreign_keys("extracted_fields")
    )
    if "extraction_run_id" not in field_columns or not has_run_fk or "ix_extracted_fields_extraction_run_id" not in field_indexes:
        with op.batch_alter_table("extracted_fields") as batch_op:
            if "extraction_run_id" not in field_columns:
                batch_op.add_column(sa.Column("extraction_run_id", sa.Integer(), nullable=True))
            if not has_run_fk:
                batch_op.create_foreign_key(
                    "fk_extracted_fields_extraction_run_id",
                    "extraction_runs",
                    ["extraction_run_id"],
                    ["id"],
                )
            if "ix_extracted_fields_extraction_run_id" not in field_indexes:
                batch_op.create_index("ix_extracted_fields_extraction_run_id", ["extraction_run_id"])


def downgrade() -> None:
    with op.batch_alter_table("extracted_fields") as batch_op:
        batch_op.drop_index("ix_extracted_fields_extraction_run_id")
        batch_op.drop_constraint("fk_extracted_fields_extraction_run_id", type_="foreignkey")
        batch_op.drop_column("extraction_run_id")
    op.drop_table("extraction_runs")
