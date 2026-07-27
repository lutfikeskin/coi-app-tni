"""Migration coverage for durable synchronous API mutation receipts."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text


def test_api_mutation_receipt_migration_upgrade_and_downgrade(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'mutation-receipts.db'}")
    migration_path = (
        Path(__file__).parents[1]
        / "alembic"
        / "versions"
        / "l8g9h0i1j2k3_add_api_mutation_receipts.py"
    )
    spec = spec_from_file_location("api_mutation_receipt_migration", migration_path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)

    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE app_users (id INTEGER PRIMARY KEY)"))
        migration.op = Operations(MigrationContext.configure(connection))
        migration.upgrade()
        inspector = inspect(connection)
        columns = {column["name"] for column in inspector.get_columns("api_mutation_receipts")}
        assert columns == {
            "id", "actor_user_id", "scope", "idempotency_key",
            "request_fingerprint", "result_json", "created_at",
        }
        unique = {tuple(item["column_names"]) for item in inspector.get_unique_constraints("api_mutation_receipts")}
        assert ("actor_user_id", "scope", "idempotency_key") in unique

        migration.downgrade()
        assert "api_mutation_receipts" not in inspect(connection).get_table_names()
