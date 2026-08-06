"""add candidate evidence schema"""
from alembic import op
import sqlalchemy as sa


revision = "p2q3r4s5t6u7"
down_revision = "o1p2q3r4s5t6"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "extraction_candidates",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("document_id", sa.Integer(), nullable=False),
        sa.Column("component_run_id", sa.Integer(), nullable=False),
        sa.Column("field_name", sa.String(), nullable=False),
        sa.Column("raw_value", sa.JSON()),
        sa.Column("normalized_value", sa.JSON()),
        sa.Column("producer_confidence", sa.Float()),
        sa.Column("validation_status", sa.String()),
        sa.Column("validation_reason_code", sa.String()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id", "document_id"],
            ["documents.tenant_id", "documents.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "document_id", "component_run_id"],
            [
                "pipeline_component_runs.tenant_id",
                "pipeline_component_runs.document_id",
                "pipeline_component_runs.id",
            ],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_extraction_candidates_tenant_id"),
        sa.UniqueConstraint(
            "tenant_id",
            "document_id",
            "id",
            name="uq_extraction_candidates_tenant_document_id",
        ),
    )
    op.create_index(
        "ix_extraction_candidates_document_field",
        "extraction_candidates",
        ["document_id", "field_name"],
    )

    op.create_table(
        "extraction_candidate_evidence",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("document_id", sa.Integer(), nullable=False),
        sa.Column("candidate_id", sa.Integer(), nullable=False),
        sa.Column("region_id", sa.Integer(), nullable=False),
        sa.Column("page_number", sa.Integer()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id", "document_id", "candidate_id"],
            [
                "extraction_candidates.tenant_id",
                "extraction_candidates.document_id",
                "extraction_candidates.id",
            ],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "document_id", "region_id"],
            [
                "document_regions.tenant_id",
                "document_regions.document_id",
                "document_regions.id",
            ],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_candidate_evidence_tenant_id"),
        sa.UniqueConstraint(
            "candidate_id",
            "region_id",
            name="uq_candidate_evidence_candidate_region",
        ),
        sa.CheckConstraint(
            "page_number IS NULL OR page_number >= 1",
            name="ck_candidate_evidence_page_positive",
        ),
    )

    with op.batch_alter_table("extracted_fields") as batch:
        batch.add_column(sa.Column("selected_candidate_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("resolution_method", sa.String(), nullable=True))
        batch.add_column(sa.Column("resolver_name", sa.String(), nullable=True))
        batch.add_column(sa.Column("resolver_version", sa.String(), nullable=True))
        batch.add_column(sa.Column("system_confidence", sa.Float(), nullable=True))
        batch.add_column(sa.Column("review_required", sa.Boolean(), nullable=True))
        batch.add_column(sa.Column("reason_codes_json", sa.JSON(), nullable=True))
        batch.create_foreign_key(
            "fk_extracted_fields_selected_candidate",
            "extraction_candidates",
            ["selected_candidate_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        batch.create_index(
            "ix_extracted_fields_selected_candidate_id",
            ["selected_candidate_id"],
        )


def downgrade():
    with op.batch_alter_table("extracted_fields") as batch:
        batch.drop_index("ix_extracted_fields_selected_candidate_id")
        batch.drop_constraint(
            "fk_extracted_fields_selected_candidate",
            type_="foreignkey",
        )
        batch.drop_column("reason_codes_json")
        batch.drop_column("review_required")
        batch.drop_column("system_confidence")
        batch.drop_column("resolver_version")
        batch.drop_column("resolver_name")
        batch.drop_column("resolution_method")
        batch.drop_column("selected_candidate_id")
    op.drop_table("extraction_candidate_evidence")
    op.drop_index(
        "ix_extraction_candidates_document_field",
        table_name="extraction_candidates",
    )
    op.drop_table("extraction_candidates")
