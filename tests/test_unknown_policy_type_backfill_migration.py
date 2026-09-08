"""Migration coverage for unknown → commercial_auto policy type backfill."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text


def test_unknown_policy_type_backfill_upgrade(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'migration.db'}")
    migration_path = (
        Path(__file__).parents[1]
        / "alembic"
        / "versions"
        / "r3s4t5u6v7w8_backfill_unknown_policy_type.py"
    )
    spec = spec_from_file_location("unknown_policy_type_backfill", migration_path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)

    with engine.begin() as connection:
        connection.execute(
            text(
                "CREATE TABLE policies ("
                "id INTEGER PRIMARY KEY, policy_type VARCHAR)"
            )
        )
        connection.execute(
            text(
                "CREATE TABLE extraction_runs ("
                "id INTEGER PRIMARY KEY, resolved_policy_type VARCHAR)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO policies (id, policy_type) VALUES "
                "(1, 'unknown'), (2, 'Unknown'), (3, ''), "
                "(4, NULL), (5, 'personal_auto')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO extraction_runs (id, resolved_policy_type) VALUES "
                "(1, 'unknown'), (2, NULL), (3, 'commercial_auto')"
            )
        )
        migration.op = Operations(MigrationContext.configure(connection))
        migration.upgrade()

        types = dict(
            connection.execute(text("SELECT id, policy_type FROM policies")).fetchall()
        )
        assert types == {
            1: "commercial_auto",
            2: "commercial_auto",
            3: "commercial_auto",
            4: "commercial_auto",
            5: "personal_auto",
        }
        runs = dict(
            connection.execute(
                text("SELECT id, resolved_policy_type FROM extraction_runs")
            ).fetchall()
        )
        assert runs == {
            1: "commercial_auto",
            2: None,
            3: "commercial_auto",
        }
