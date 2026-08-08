from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Integer,
    JSON,
    MetaData,
    String,
    Table,
    create_engine,
    inspect,
)


_REPO_ROOT = Path(__file__).parents[1]
_M03_PATH = _REPO_ROOT / "alembic/versions/o1p2q3r4s5t6_add_document_core_schema.py"
_M05_PATH = _REPO_ROOT / "alembic/versions/p2q3r4s5t6u7_add_candidate_evidence_schema.py"
_M07RB_PATH = (
    _REPO_ROOT / "alembic/versions/q3r4s5t6u7v8_document_pages_component_run_uniqueness.py"
)


def _load_migration(path: Path, module_name: str):
    spec = spec_from_file_location(module_name, path)
    module = module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


def test_document_core_migration_is_additive_and_text_free(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'm03.db'}")
    metadata = MetaData()
    Table("documents", metadata, Column("id", Integer, primary_key=True), Column("tenant_id", Integer, nullable=False))
    Table("extraction_runs", metadata, Column("id", Integer, primary_key=True), Column("tenant_id", Integer, nullable=False), Column("document_id", Integer), Column("correlation_id", String, nullable=False), Column("document_sha256", String, nullable=False), Column("started_at", DateTime, nullable=False))
    metadata.create_all(engine)
    module = _load_migration(_M03_PATH, "m03")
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


def test_document_pages_component_run_uniqueness_migration(tmp_path):
    """M07R-B: component_run_id NOT NULL + unique includes component_run_id."""
    engine = create_engine(f"sqlite:///{tmp_path / 'm07rb.db'}")
    metadata = MetaData()
    Table(
        "documents",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("tenant_id", Integer, nullable=False),
    )
    Table(
        "extraction_runs",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("tenant_id", Integer, nullable=False),
        Column("document_id", Integer),
        Column("correlation_id", String, nullable=False),
        Column("document_sha256", String, nullable=False),
        Column("started_at", DateTime, nullable=False),
    )
    Table(
        "extracted_fields",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("document_id", Integer, nullable=False),
        Column("extraction_run_id", Integer),
        Column("field_name", String, nullable=False),
        Column("raw_value", JSON),
        Column("normalized_value", JSON),
        Column("confidence", String),
        Column("provenance", JSON),
        Column("human_corrected", Boolean),
    )
    metadata.create_all(engine)

    m03 = _load_migration(_M03_PATH, "m03_document_core")
    m05 = _load_migration(_M05_PATH, "m05_candidate_evidence")
    m07rb = _load_migration(_M07RB_PATH, "m07rb_page_uniqueness")

    with engine.begin() as connection:
        ops = Operations(MigrationContext.configure(connection, opts={"render_as_batch": True}))
        m03.op = ops
        m05.op = ops
        m07rb.op = ops
        m03.upgrade()
        m05.upgrade()
        m07rb.upgrade()

        inspector = inspect(connection)
        page_uniques = {
            item["name"]: tuple(item["column_names"])
            for item in inspector.get_unique_constraints("document_pages")
        }
        assert "uq_document_pages_document_page" not in page_uniques
        assert page_uniques.get("uq_document_pages_tenant_document_component_run_page") == (
            "tenant_id",
            "document_id",
            "component_run_id",
            "page_number",
        )
        component_run_col = next(
            col
            for col in inspector.get_columns("document_pages")
            if col["name"] == "component_run_id"
        )
        assert component_run_col["nullable"] is False

        m07rb.downgrade()
        inspector = inspect(connection)
        page_uniques_after = {
            item["name"]: tuple(item["column_names"])
            for item in inspector.get_unique_constraints("document_pages")
        }
        assert "uq_document_pages_tenant_document_component_run_page" not in page_uniques_after
        assert page_uniques_after.get("uq_document_pages_document_page") == (
            "document_id",
            "page_number",
        )
        component_run_col_after = next(
            col
            for col in inspector.get_columns("document_pages")
            if col["name"] == "component_run_id"
        )
        assert component_run_col_after["nullable"] is True