from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Column, DateTime, Integer, MetaData, String, Table, create_engine, inspect


def test_document_core_migration_is_additive_and_text_free(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'm03.db'}")
    metadata = MetaData()
    Table("documents", metadata, Column("id", Integer, primary_key=True), Column("tenant_id", Integer, nullable=False))
    Table("extraction_runs", metadata, Column("id", Integer, primary_key=True), Column("tenant_id", Integer, nullable=False), Column("document_id", Integer), Column("correlation_id", String, nullable=False), Column("document_sha256", String, nullable=False), Column("started_at", DateTime, nullable=False))
    metadata.create_all(engine)
    path = Path(__file__).parents[1] / "alembic/versions/o1p2q3r4s5t6_add_document_core_schema.py"
    spec = spec_from_file_location("m03", path)
    module = module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    with engine.begin() as connection:
        module.op = Operations(MigrationContext.configure(connection, opts={"render_as_batch": True}))
        module.upgrade()
        inspector = inspect(connection)
        assert {"pipeline_component_runs", "document_pages", "document_regions"} <= set(inspector.get_table_names())
        assert ("tenant_id", "document_id", "component_run_id") in {tuple(fk["constrained_columns"]) for fk in inspector.get_foreign_keys("document_pages")}
        for table in ("pipeline_component_runs", "document_pages", "document_regions"):
            assert all(fk["options"].get("ondelete") == "RESTRICT" for fk in inspector.get_foreign_keys(table))
        component_fks = {tuple(fk["constrained_columns"]) for fk in inspector.get_foreign_keys("pipeline_component_runs")}
        region_fks = {tuple(fk["constrained_columns"]) for fk in inspector.get_foreign_keys("document_regions")}
        assert ("tenant_id", "document_id", "extraction_run_id") in component_fks
        assert {
            ("tenant_id", "document_id", "page_id"),
            ("tenant_id", "document_id", "component_run_id"),
            ("tenant_id", "document_id", "parent_region_id"),
        } <= region_fks
        assert "ck_document_regions_horizontal_box" in {item["name"] for item in inspector.get_check_constraints("document_regions")}
        assert "ck_document_regions_vertical_box" in {item["name"] for item in inspector.get_check_constraints("document_regions")}
        assert not {"text", "raw_text", "payload"} & {column["name"] for column in inspector.get_columns("document_regions")}
        module.downgrade()
        assert not {"pipeline_component_runs", "document_pages", "document_regions"} & set(inspect(connection).get_table_names())
        assert "uq_extraction_runs_tenant_document_id" in {item["name"] for item in inspect(connection).get_unique_constraints("extraction_runs")}
