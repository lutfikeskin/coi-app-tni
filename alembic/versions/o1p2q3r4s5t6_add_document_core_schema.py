"""add document core schema"""
from alembic import op
import sqlalchemy as sa

revision = "o1p2q3r4s5t6"
down_revision = "n0o1p2q3r4s5"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    document_uniques = {item["name"] for item in inspector.get_unique_constraints("documents")}
    run_uniques = {item["name"] for item in inspector.get_unique_constraints("extraction_runs")}
    if "uq_documents_tenant_id" not in document_uniques:
        with op.batch_alter_table("documents") as batch:
            batch.create_unique_constraint("uq_documents_tenant_id", ["tenant_id", "id"])
    for name, columns in (("uq_extraction_runs_tenant_id", ["tenant_id", "id"]), ("uq_extraction_runs_tenant_document_id", ["tenant_id", "document_id", "id"])):
        if name not in run_uniques:
            with op.batch_alter_table("extraction_runs") as batch:
                batch.create_unique_constraint(name, columns)
    op.create_table("pipeline_component_runs",
        sa.Column("id", sa.Integer(), primary_key=True), sa.Column("tenant_id", sa.Integer(), nullable=False, server_default="1"), sa.Column("document_id", sa.Integer(), nullable=False), sa.Column("extraction_run_id", sa.Integer(), nullable=False), sa.Column("component_type", sa.String(), nullable=False), sa.Column("implementation_name", sa.String(), nullable=False), sa.Column("implementation_version", sa.String(), nullable=False), sa.Column("provider_code", sa.String()), sa.Column("model_name", sa.String()), sa.Column("config_fingerprint", sa.String()), sa.Column("status", sa.String(), nullable=False, server_default="started"), sa.Column("error_class", sa.String()), sa.Column("attempt_number", sa.Integer(), nullable=False, server_default="1"), sa.Column("started_at", sa.DateTime(), nullable=False), sa.Column("completed_at", sa.DateTime()), sa.Column("duration_ms", sa.Integer()), sa.Column("input_tokens", sa.Integer()), sa.Column("output_tokens", sa.Integer()), sa.Column("total_tokens", sa.Integer()), sa.Column("cost", sa.Float()),
        sa.ForeignKeyConstraint(["tenant_id", "document_id"], ["documents.tenant_id", "documents.id"], ondelete="RESTRICT"), sa.ForeignKeyConstraint(["tenant_id", "document_id", "extraction_run_id"], ["extraction_runs.tenant_id", "extraction_runs.document_id", "extraction_runs.id"], ondelete="RESTRICT"), sa.UniqueConstraint("tenant_id", "id", name="uq_pipeline_component_runs_tenant_id"), sa.UniqueConstraint("tenant_id", "document_id", "id", name="uq_pipeline_component_runs_tenant_document_id"), sa.CheckConstraint("attempt_number >= 1", name="ck_component_runs_attempt_positive"))
    op.create_index("ix_component_runs_document_type", "pipeline_component_runs", ["document_id", "component_type"])
    op.create_table("document_pages",
        sa.Column("id", sa.Integer(), primary_key=True), sa.Column("tenant_id", sa.Integer(), nullable=False, server_default="1"), sa.Column("document_id", sa.Integer(), nullable=False), sa.Column("component_run_id", sa.Integer()), sa.Column("page_number", sa.Integer(), nullable=False), sa.Column("width", sa.Float()), sa.Column("height", sa.Float()), sa.Column("rotation_degrees", sa.Integer()), sa.Column("quality_status", sa.String()), sa.Column("classification", sa.String()), sa.Column("artifact_reference", sa.String()),
        sa.ForeignKeyConstraint(["tenant_id", "document_id"], ["documents.tenant_id", "documents.id"], ondelete="RESTRICT"), sa.ForeignKeyConstraint(["tenant_id", "document_id", "component_run_id"], ["pipeline_component_runs.tenant_id", "pipeline_component_runs.document_id", "pipeline_component_runs.id"], ondelete="RESTRICT"), sa.UniqueConstraint("document_id", "page_number", name="uq_document_pages_document_page"), sa.UniqueConstraint("tenant_id", "id", name="uq_document_pages_tenant_id"), sa.UniqueConstraint("tenant_id", "document_id", "id", name="uq_document_pages_tenant_document_id"), sa.CheckConstraint("page_number >= 1", name="ck_document_pages_page_positive"))
    op.create_table("document_regions",
        sa.Column("id", sa.Integer(), primary_key=True), sa.Column("tenant_id", sa.Integer(), nullable=False, server_default="1"), sa.Column("document_id", sa.Integer(), nullable=False), sa.Column("page_id", sa.Integer(), nullable=False), sa.Column("component_run_id", sa.Integer(), nullable=False), sa.Column("parent_region_id", sa.Integer()), sa.Column("region_type", sa.String(), nullable=False), sa.Column("reading_order", sa.Integer(), nullable=False, server_default="0"), sa.Column("bbox_left", sa.Float(), nullable=False), sa.Column("bbox_top", sa.Float(), nullable=False), sa.Column("bbox_right", sa.Float(), nullable=False), sa.Column("bbox_bottom", sa.Float(), nullable=False), sa.Column("confidence", sa.Float()),
        sa.ForeignKeyConstraint(["tenant_id", "document_id", "page_id"], ["document_pages.tenant_id", "document_pages.document_id", "document_pages.id"], ondelete="RESTRICT"), sa.ForeignKeyConstraint(["tenant_id", "document_id", "component_run_id"], ["pipeline_component_runs.tenant_id", "pipeline_component_runs.document_id", "pipeline_component_runs.id"], ondelete="RESTRICT"), sa.ForeignKeyConstraint(["tenant_id", "document_id", "parent_region_id"], ["document_regions.tenant_id", "document_regions.document_id", "document_regions.id"], ondelete="RESTRICT"), sa.UniqueConstraint("tenant_id", "id", name="uq_document_regions_tenant_id"), sa.UniqueConstraint("tenant_id", "document_id", "id", name="uq_document_regions_tenant_document_id"), sa.CheckConstraint("bbox_left >= 0 AND bbox_left <= bbox_right AND bbox_right <= 1", name="ck_document_regions_horizontal_box"), sa.CheckConstraint("bbox_top >= 0 AND bbox_top <= bbox_bottom AND bbox_bottom <= 1", name="ck_document_regions_vertical_box"))


def downgrade():
    op.drop_index("ix_component_runs_document_type", table_name="pipeline_component_runs")
    op.drop_table("document_regions")
    op.drop_table("document_pages")
    op.drop_table("pipeline_component_runs")
    # Retain parent tenant uniqueness: it may predate M03 and must not be weakened.
