"""Migration coverage for COI email operation CC recipients."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text


def test_coi_email_operation_cc_migration_upgrade_and_downgrade(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'migration.db'}")
    migration_path = (
        Path(__file__).parents[1]
        / "alembic"
        / "versions"
        / "t5u6v7w8x9y0_add_coi_email_operation_cc.py"
    )
    spec = spec_from_file_location("coi_email_operation_cc_migration", migration_path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)

    with engine.begin() as connection:
        connection.execute(
            text(
                "CREATE TABLE coi_email_operations ("
                "id INTEGER PRIMARY KEY, recipients_json JSON NOT NULL)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO coi_email_operations (recipients_json) VALUES ('[\"a@example.com\"]')"
            )
        )
        migration.op = Operations(MigrationContext.configure(connection))
        migration.upgrade()
        columns = {
            column["name"] for column in inspect(connection).get_columns("coi_email_operations")
        }
        assert "cc_recipients_json" in columns
        assert (
            connection.execute(text("SELECT cc_recipients_json FROM coi_email_operations")).scalar()
            == "[]"
        )

        migration.downgrade()
        columns = {
            column["name"] for column in inspect(connection).get_columns("coi_email_operations")
        }
        assert "cc_recipients_json" not in columns


def test_sqlite_compatibility_upgrade_adds_cc_column_to_legacy_db(tmp_path):
    from core.database import init_db

    db_path = tmp_path / "legacy.db"
    legacy = create_engine(f"sqlite:///{db_path}")
    with legacy.begin() as connection:
        connection.execute(
            text(
                "CREATE TABLE coi_email_operations ("
                "id INTEGER PRIMARY KEY, recipients_json JSON NOT NULL)"
            )
        )
    legacy.dispose()

    engine = init_db(str(db_path))
    try:
        columns = {column["name"] for column in inspect(engine).get_columns("coi_email_operations")}
    finally:
        engine.dispose()
    assert "cc_recipients_json" in columns
