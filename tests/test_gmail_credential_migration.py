import importlib.util
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text

from core.database import init_db


def _legacy_app_users(connection):
    connection.execute(
        text(
            "CREATE TABLE app_users ("
            "id INTEGER PRIMARY KEY, email VARCHAR NOT NULL UNIQUE"
            ")"
        )
    )


def test_persistent_gmail_migration_upgrade_and_downgrade(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'migration.db'}")
    migration_path = (
        Path(__file__).parents[1]
        / "alembic"
        / "versions"
        / "a4c9e1f7b2d6_add_persistent_gmail_credentials.py"
    )
    spec = importlib.util.spec_from_file_location("persistent_gmail_migration", migration_path)
    assert spec and spec.loader
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with engine.begin() as connection:
        _legacy_app_users(connection)
        monkeypatch.setattr(
            migration,
            "op",
            Operations(MigrationContext.configure(connection)),
        )
        migration.upgrade()
        inspector = inspect(connection)
        assert "gmail_oauth_credentials" in inspector.get_table_names()
        assert {"google_subject", "google_issuer"} <= {
            column["name"] for column in inspector.get_columns("app_users")
        }

        migration.downgrade()
        inspector = inspect(connection)
        assert "gmail_oauth_credentials" not in inspector.get_table_names()
        assert not ({"google_subject", "google_issuer"} & {
            column["name"] for column in inspector.get_columns("app_users")
        })


def test_init_db_adds_identity_columns_to_legacy_database(tmp_path):
    db_path = tmp_path / "legacy.db"
    engine = create_engine(f"sqlite:///{db_path}")
    with engine.begin() as connection:
        _legacy_app_users(connection)
    engine.dispose()

    upgraded = init_db(str(db_path))
    inspector = inspect(upgraded)
    assert "gmail_oauth_credentials" in inspector.get_table_names()
    assert {"google_subject", "google_issuer"} <= {
        column["name"] for column in inspector.get_columns("app_users")
    }
