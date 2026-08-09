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
    text,
)


_REPO_ROOT = Path(__file__).parents[1]
_M03_PATH = _REPO_ROOT / "alembic/versions/o1p2q3r4s5t6_add_document_core_schema.py"
_M05_PATH = _REPO_ROOT / "alembic/versions/p2q3r4s5t6u7_add_candidate_evidence_schema.py"
_M07RC_PATH = (
    _REPO_ROOT / "alembic/versions/r4s5t6u7v8w9_add_candidate_entity_identity.py"
)
_M07RD_PATH = (
    _REPO_ROOT
    / "alembic/versions/s5t6u7v8w9x0_extracted_fields_selected_candidate_composite_fk.py"
)
_CANDIDATE_IDENTITY_COLUMNS = {"entity_type", "entity_key", "ordinal"}

_RESOLUTION_COLUMNS = {
    "selected_candidate_id",
    "resolution_method",
    "resolver_name",
    "resolver_version",
    "system_confidence",
    "review_required",
    "reason_codes_json",
}


def _load_migration(path: Path, module_name: str):
    spec = spec_from_file_location(module_name, path)
    module = module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


def test_candidate_evidence_migration_is_additive_and_text_free(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'm05.db'}")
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

    with engine.begin() as connection:
        ops = Operations(MigrationContext.configure(connection, opts={"render_as_batch": True}))
        m03.op = ops
        m05.op = ops
        m03.upgrade()
        m05.upgrade()

        connection.execute(
            text("INSERT INTO documents (id, tenant_id) VALUES (101, 7)")
        )
        connection.execute(
            text(
                "INSERT INTO extracted_fields "
                "(id, document_id, field_name) VALUES (101, 101, 'policy.number')"
            )
        )

        inspector = inspect(connection)
        assert {"extraction_candidates", "extraction_candidate_evidence"} <= set(
            inspector.get_table_names()
        )

        candidate_fks = {
            tuple(fk["constrained_columns"]): fk for fk in inspector.get_foreign_keys("extraction_candidates")
        }
        assert ("tenant_id", "document_id") in candidate_fks
        assert ("tenant_id", "document_id", "component_run_id") in candidate_fks
        assert all(
            fk["options"].get("ondelete") == "RESTRICT"
            for fk in inspector.get_foreign_keys("extraction_candidates")
        )

        evidence_fks = {
            tuple(fk["constrained_columns"]): fk
            for fk in inspector.get_foreign_keys("extraction_candidate_evidence")
        }
        assert ("tenant_id", "document_id", "candidate_id") in evidence_fks
        assert ("tenant_id", "document_id", "region_id") in evidence_fks
        assert all(
            fk["options"].get("ondelete") == "RESTRICT"
            for fk in inspector.get_foreign_keys("extraction_candidate_evidence")
        )

        candidate_uniques = {
            item["name"] for item in inspector.get_unique_constraints("extraction_candidates")
        }
        assert "uq_extraction_candidates_tenant_id" in candidate_uniques
        assert "uq_extraction_candidates_tenant_document_id" in candidate_uniques
        assert "ix_extraction_candidates_document_field" in {
            item["name"] for item in inspector.get_indexes("extraction_candidates")
        }

        evidence_uniques = {
            item["name"] for item in inspector.get_unique_constraints("extraction_candidate_evidence")
        }
        assert "uq_candidate_evidence_tenant_id" in evidence_uniques
        assert "uq_candidate_evidence_candidate_region" in evidence_uniques
        assert "ck_candidate_evidence_page_positive" in {
            item["name"] for item in inspector.get_check_constraints("extraction_candidate_evidence")
        }

        forbidden = {"text", "raw_text", "payload", "snippet"}
        for table in ("extraction_candidates", "extraction_candidate_evidence"):
            assert not forbidden & {column["name"] for column in inspector.get_columns(table)}

        evidence_cols = {column["name"]: column for column in inspector.get_columns("extraction_candidate_evidence")}
        assert evidence_cols["region_id"]["nullable"] is False

        field_cols = {column["name"]: column for column in inspector.get_columns("extracted_fields")}
        assert _RESOLUTION_COLUMNS <= set(field_cols)
        assert "entity_type" not in field_cols
        assert "entity_key" not in field_cols
        for name in _RESOLUTION_COLUMNS:
            assert field_cols[name]["nullable"] is True

        selected_fks = [
            fk
            for fk in inspector.get_foreign_keys("extracted_fields")
            if fk.get("constrained_columns") == ["selected_candidate_id"]
        ]
        assert selected_fks
        assert selected_fks[0]["referred_table"] == "extraction_candidates"
        assert selected_fks[0]["options"].get("ondelete") == "RESTRICT"
        assert "ix_extracted_fields_selected_candidate_id" in {
            item["name"] for item in inspector.get_indexes("extracted_fields")
        }

        m07rc = _load_migration(_M07RC_PATH, "m07rc_candidate_entity_identity")
        m07rc.op = ops
        m07rc.upgrade()
        after_identity = inspect(connection)
        candidate_cols = {
            column["name"]: column
            for column in after_identity.get_columns("extraction_candidates")
        }
        assert _CANDIDATE_IDENTITY_COLUMNS <= set(candidate_cols)
        for name in _CANDIDATE_IDENTITY_COLUMNS:
            assert candidate_cols[name]["nullable"] is True
        assert "ix_extraction_candidates_document_field_entity" in {
            item["name"] for item in after_identity.get_indexes("extraction_candidates")
        }
        field_cols_after = {
            column["name"] for column in after_identity.get_columns("extracted_fields")
        }
        assert "entity_type" not in field_cols_after
        assert "entity_key" not in field_cols_after

        m07rd = _load_migration(
            _M07RD_PATH, "m07rd_selected_candidate_composite_fk"
        )
        m07rd.op = ops
        m07rd.upgrade()
        after_selected_fk = inspect(connection)
        field_cols_selected_fk = {
            column["name"]: column
            for column in after_selected_fk.get_columns("extracted_fields")
        }
        assert field_cols_selected_fk["tenant_id"]["nullable"] is False
        assert connection.execute(
            text("SELECT tenant_id FROM extracted_fields WHERE id = 101")
        ).scalar_one() == 7

        selected_fks = {
            tuple(fk["constrained_columns"]): fk
            for fk in after_selected_fk.get_foreign_keys("extracted_fields")
        }
        selected_fk = selected_fks[("tenant_id", "document_id", "selected_candidate_id")]
        assert selected_fk["name"] == "fk_extracted_fields_selected_candidate"
        assert selected_fk["referred_table"] == "extraction_candidates"
        assert selected_fk["referred_columns"] == ["tenant_id", "document_id", "id"]
        assert selected_fk["options"].get("ondelete") == "RESTRICT"
        assert "uq_extracted_fields_tenant_id" in {
            item["name"]
            for item in after_selected_fk.get_unique_constraints("extracted_fields")
        }
        assert "ix_extracted_fields_selected_candidate_id" in {
            item["name"]
            for item in after_selected_fk.get_indexes("extracted_fields")
        }
        assert connection.execute(
            text("SELECT selected_candidate_id FROM extracted_fields WHERE id = 101")
        ).scalar_one() is None

        m07rd.downgrade()
        after_selected_fk_downgrade = inspect(connection)
        assert "tenant_id" not in {
            column["name"]
            for column in after_selected_fk_downgrade.get_columns("extracted_fields")
        }
        downgraded_fks = {
            tuple(fk["constrained_columns"]): fk
            for fk in after_selected_fk_downgrade.get_foreign_keys("extracted_fields")
        }
        downgraded_fk = downgraded_fks[("selected_candidate_id",)]
        assert downgraded_fk["name"] == "fk_extracted_fields_selected_candidate"
        assert downgraded_fk["referred_table"] == "extraction_candidates"
        assert downgraded_fk["options"].get("ondelete") == "RESTRICT"

        m07rc.downgrade()
        after_downgrade = inspect(connection)
        candidate_cols_after = {
            column["name"]
            for column in after_downgrade.get_columns("extraction_candidates")
        }
        assert not _CANDIDATE_IDENTITY_COLUMNS & candidate_cols_after
        assert "ix_extraction_candidates_document_field_entity" not in {
            item["name"] for item in after_downgrade.get_indexes("extraction_candidates")
        }

        m05.downgrade()
        after = inspect(connection)
        assert not {"extraction_candidates", "extraction_candidate_evidence"} & set(
            after.get_table_names()
        )
        remaining_field_cols = {column["name"] for column in after.get_columns("extracted_fields")}
        assert not _RESOLUTION_COLUMNS & remaining_field_cols
        assert {"pipeline_component_runs", "document_pages", "document_regions"} <= set(
            after.get_table_names()
        )
