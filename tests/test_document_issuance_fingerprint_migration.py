"""Migration coverage for generated-document fingerprints."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text

_FINGERPRINT_INDEXES = {
    "ix_document_fingerprints_sha256",
    "ix_document_fingerprints_document_uid",
    "ix_document_fingerprints_policy_number_key",
}
_ISSUANCE_INDEX = "ix_document_issuances_content_sha256"
_LEGACY_TABLE = (
    "CREATE TABLE document_issuances ("
    "id INTEGER PRIMARY KEY, tenant_id INTEGER NOT NULL DEFAULT 1, "
    "holder_name VARCHAR NOT NULL, holder_name_key VARCHAR NOT NULL, "
    "document_kind VARCHAR NOT NULL, delivery_channel VARCHAR NOT NULL)"
)


def _load_migration():
    path = (
        Path(__file__).parents[1]
        / "alembic"
        / "versions"
        / "e6f7a8b9c0d1_add_document_issuance_fingerprints.py"
    )
    spec = spec_from_file_location("document_fingerprints_migration", path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def test_fingerprint_migration_upgrade_keeps_rows_and_downgrade_reverts(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'migration.db'}")
    migration = _load_migration()
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE policies (id INTEGER PRIMARY KEY)"))
        connection.execute(text("CREATE TABLE app_users (id INTEGER PRIMARY KEY)"))
        connection.execute(text(_LEGACY_TABLE))
        connection.execute(
            text(
                "INSERT INTO document_issuances "
                "(holder_name, holder_name_key, document_kind, delivery_channel) "
                "VALUES ('Acme', 'acme', 'certificate_of_insurance', 'single_pdf')"
            )
        )
        migration.op = Operations(MigrationContext.configure(connection))
        migration.upgrade()
        inspector = inspect(connection)
        assert "document_fingerprints" in inspector.get_table_names()
        assert _FINGERPRINT_INDEXES <= {
            i["name"] for i in inspector.get_indexes("document_fingerprints")
        }
        assert "content_sha256" in {c["name"] for c in inspector.get_columns("document_issuances")}
        assert _ISSUANCE_INDEX in {i["name"] for i in inspector.get_indexes("document_issuances")}
        row = connection.execute(
            text("SELECT holder_name, content_sha256 FROM document_issuances")
        ).one()
        assert tuple(row) == ("Acme", None)

        migration.downgrade()
        inspector = inspect(connection)
        assert "document_fingerprints" not in inspector.get_table_names()
        assert "content_sha256" not in {
            c["name"] for c in inspector.get_columns("document_issuances")
        }
        assert connection.execute(text("SELECT count(*) FROM document_issuances")).scalar() == 1


def test_sqlite_compatibility_upgrade_adds_fingerprint_storage_to_legacy_db(tmp_path):
    from core.database import init_db

    db_path = tmp_path / "legacy.db"
    legacy = create_engine(f"sqlite:///{db_path}")
    with legacy.begin() as connection:
        connection.execute(text(_LEGACY_TABLE))
    legacy.dispose()

    engine = init_db(str(db_path))
    try:
        inspector = inspect(engine)
        tables = set(inspector.get_table_names())
        columns = {c["name"] for c in inspector.get_columns("document_issuances")}
        indexes = {i["name"] for i in inspector.get_indexes("document_issuances")}
    finally:
        engine.dispose()
    assert "document_fingerprints" in tables
    assert "content_sha256" in columns
    assert _ISSUANCE_INDEX in indexes
