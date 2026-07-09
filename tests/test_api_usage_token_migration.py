"""Migration coverage for aggregate extraction-run provider accounting."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text


def test_api_usage_token_breakdown_migration_upgrade_and_downgrade(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'migration.db'}")
    migration_path = (
        Path(__file__).parents[1]
        / "alembic"
        / "versions"
        / "d0e1f2a3b4c5_add_api_usage_token_breakdown.py"
    )
    spec = spec_from_file_location("api_usage_token_migration", migration_path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)

    with engine.begin() as connection:
        connection.execute(
            text(
                "CREATE TABLE api_usage ("
                "id INTEGER PRIMARY KEY, input_tokens INTEGER, "
                "output_tokens INTEGER, cost FLOAT)"
            )
        )
        migration.op = Operations(MigrationContext.configure(connection))
        migration.upgrade()
        columns = {column["name"] for column in inspect(connection).get_columns("api_usage")}
        assert {"cached_input_tokens", "total_tokens"} <= columns

        migration.downgrade()
        columns = {column["name"] for column in inspect(connection).get_columns("api_usage")}
        assert "cached_input_tokens" not in columns
        assert "total_tokens" not in columns
