"""Ensure the additive extraction-run migration is safe after ORM bootstrap."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect

from core.database import Base


def test_extraction_run_migration_handles_precreated_orm_tables(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'migration.db'}")
    Base.metadata.create_all(engine)
    migration_path = (
        Path(__file__).parents[1]
        / "alembic"
        / "versions"
        / "c9f0a1b2d3e4_add_extraction_runs.py"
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
