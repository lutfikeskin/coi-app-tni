"""Ensure the additive extraction-run migration is safe after ORM bootstrap."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text

from core.database import Base, init_db


def test_extraction_run_migration_handles_precreated_orm_tables(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'migration.db'}")
    Base.metadata.create_all(engine)
    migration_path = (
        Path(__file__).parents[1] / "alembic" / "versions" / "c9f0a1b2d3e4_add_extraction_runs.py"
    )
    spec = spec_from_file_location("extraction_run_migration", migration_path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)

    with engine.begin() as connection:
        migration.op = Operations(MigrationContext.configure(connection))
        migration.upgrade()
        inspector = inspect(connection)
        assert "extraction_runs" in inspector.get_table_names()
        assert "extraction_run_id" in {
            column["name"] for column in inspector.get_columns("extracted_fields")
        }


def _load_migration(name: str):
    migration_path = Path(__file__).parents[1] / "alembic" / "versions" / name
    spec = spec_from_file_location(name.removesuffix(".py"), migration_path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def test_extraction_run_actor_migration_upgrade_and_downgrade(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'actor-migration.db'}")
    migration = _load_migration("ab12cd34ef56_add_extraction_run_actor.py")
    assert migration.down_revision == "u6v7w8x9y0z1"

    with engine.begin() as connection:
        connection.execute(
            text("CREATE TABLE app_users (id INTEGER PRIMARY KEY, email VARCHAR NOT NULL)")
        )
        connection.execute(
            text(
                "CREATE TABLE extraction_runs ("
                "id INTEGER PRIMARY KEY, tenant_id INTEGER NOT NULL DEFAULT 1, "
                "correlation_id VARCHAR NOT NULL UNIQUE, document_sha256 VARCHAR NOT NULL, "
                "status VARCHAR NOT NULL, started_at DATETIME NOT NULL)"
            )
        )
        connection.execute(
            text(
                "CREATE UNIQUE INDEX uq_extraction_runs_tenant_id "
                "ON extraction_runs (tenant_id, id)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO extraction_runs (tenant_id, correlation_id, document_sha256, "
                "status, started_at) VALUES (1, 'legacy-run', 'abc', 'succeeded', "
                "'2026-01-01 00:00:00')"
            )
        )
        migration.op = Operations(MigrationContext.configure(connection))
        migration.upgrade()

        inspector = inspect(connection)
        columns = {column["name"]: column for column in inspector.get_columns("extraction_runs")}
        assert "actor_user_id" in columns
        assert columns["actor_user_id"]["nullable"] is True
        foreign_keys = {fk["name"]: fk for fk in inspector.get_foreign_keys("extraction_runs")}
        assert foreign_keys["fk_extraction_runs_actor_user_id"]["referred_table"] == "app_users"
        assert foreign_keys["fk_extraction_runs_actor_user_id"]["options"].get("ondelete") == (
            "SET NULL"
        )
        indexes = {index["name"]: index for index in inspector.get_indexes("extraction_runs")}
        assert indexes["ix_extraction_runs_actor_started"]["column_names"] == [
            "actor_user_id",
            "started_at",
        ]
        assert "uq_extraction_runs_tenant_id" in indexes
        rows = connection.execute(
            text("SELECT correlation_id, actor_user_id FROM extraction_runs")
        ).all()
        assert rows == [("legacy-run", None)]

        migration.downgrade()
        inspector = inspect(connection)
        assert "actor_user_id" not in {
            column["name"] for column in inspector.get_columns("extraction_runs")
        }
        assert "ix_extraction_runs_actor_started" not in {
            index["name"] for index in inspector.get_indexes("extraction_runs")
        }


def test_sqlite_compatibility_upgrade_adds_extraction_run_actor_column(tmp_path):
    db_path = tmp_path / "legacy-runs.db"
    engine = init_db(str(db_path))
    with engine.begin() as connection:
        # SQLite cannot DROP a column named in a foreign key clause, so rebuild
        # the table the way a pre-migration file would look: same columns, no
        # actor_user_id and no actor index.
        legacy_columns = ", ".join(
            column["name"]
            for column in inspect(connection).get_columns("extraction_runs")
            if column["name"] != "actor_user_id"
        )
        connection.execute(
            text(
                f"CREATE TABLE extraction_runs_legacy AS SELECT {legacy_columns} FROM extraction_runs"
            )
        )
        connection.execute(text("DROP TABLE extraction_runs"))
        connection.execute(text("ALTER TABLE extraction_runs_legacy RENAME TO extraction_runs"))
    engine.dispose()

    engine = init_db(str(db_path))
    try:
        inspector = inspect(engine)
        columns = {column["name"] for column in inspector.get_columns("extraction_runs")}
        indexes = {index["name"] for index in inspector.get_indexes("extraction_runs")}
    finally:
        engine.dispose()
    assert "actor_user_id" in columns
    assert "ix_extraction_runs_actor_started" in indexes
