"""Migration coverage for durable jobs, outbox delivery, and artifact metadata."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text


def test_job_artifact_migration_upgrade_and_downgrade(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'operations-migration.db'}")
    migration_path = (
        Path(__file__).parents[1]
        / "alembic"
        / "versions"
        / "j6e7f8g9h0i1_add_jobs_outbox_artifacts.py"
    )
    spec = spec_from_file_location("job_artifact_migration", migration_path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)

    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE app_users (id INTEGER PRIMARY KEY)"))
        connection.execute(text("CREATE TABLE policies (id INTEGER PRIMARY KEY)"))
        migration.op = Operations(MigrationContext.configure(connection))
        migration.upgrade()
        inspector = inspect(connection)
        assert {"jobs", "job_outbox", "artifacts"}.issubset(inspector.get_table_names())
        assert {"status", "lease_token", "request_fingerprint"}.issubset(
            {column["name"] for column in inspector.get_columns("jobs")}
        )
        assert {"payload_json", "lease_expires_at"}.issubset(
            {column["name"] for column in inspector.get_columns("job_outbox")}
        )
        assert {"storage_key", "sha256", "expires_at"}.issubset(
            {column["name"] for column in inspector.get_columns("artifacts")}
        )

        migration.downgrade()
        assert not {"jobs", "job_outbox", "artifacts"}.intersection(
            inspect(connection).get_table_names()
        )
