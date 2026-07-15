"""Migration coverage for bounded expiration-window report queries."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text


def test_policy_expiration_index_migration_upgrade_and_downgrade(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'migration.db'}")
    migration_path = (
        Path(__file__).parents[1]
        / "alembic"
        / "versions"
        / "i5d6e7f8g9h0_index_policy_expiration_date.py"
    )
    spec = spec_from_file_location("policy_expiration_index_migration", migration_path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)

    with engine.begin() as connection:
        connection.execute(
            text("CREATE TABLE policies (id INTEGER PRIMARY KEY, expiration_date DATE)")
        )
        migration.op = Operations(MigrationContext.configure(connection))
        migration.upgrade()
        indexes = {index["name"] for index in inspect(connection).get_indexes("policies")}
        assert "ix_policies_expiration_date" in indexes

        migration.downgrade()
        indexes = {index["name"] for index in inspect(connection).get_indexes("policies")}
        assert "ix_policies_expiration_date" not in indexes
