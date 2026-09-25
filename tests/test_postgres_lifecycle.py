"""Disposable-database coverage for PostgreSQL schema and migration lifecycle."""

from __future__ import annotations

import pytest
from alembic.config import Config
from sqlalchemy import inspect, text

from alembic import command
from core.database import Base, create_engine
from core.postgres_schema import (
    BASELINE_REVISION,
    PostgresSchemaError,
    bootstrap_empty_postgres,
    repository_heads,
    verify_postgres_schema,
)

pytestmark = pytest.mark.postgres


def _alembic_upgrade(monkeypatch, database_url: str) -> None:
    monkeypatch.setenv("DATABASE_URL", database_url)
    command.upgrade(Config("alembic.ini"), "head")


def test_empty_database_bootstraps_to_head_with_schema_parity(
    postgres_database_factory,
    monkeypatch,
):
    database_url = postgres_database_factory()

    _alembic_upgrade(monkeypatch, database_url)

    engine = create_engine(database_url)
    try:
        assert verify_postgres_schema(engine) == repository_heads()[0]
        actual_tables = set(inspect(engine).get_table_names(schema="public"))
        expected_tables = {table.name for table in Base.metadata.sorted_tables}
        assert actual_tables == expected_tables | {"alembic_version"}
        assert {"data_migration_runs", "data_migration_row_maps"} <= actual_tables
    finally:
        engine.dispose()


def test_baseline_upgrades_through_new_lineage_migration(
    postgres_database_factory,
    monkeypatch,
):
    database_url = postgres_database_factory()
    engine = create_engine(database_url)
    try:
        with engine.begin() as connection:
            assert bootstrap_empty_postgres(connection) is True
            revision = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
            assert revision == BASELINE_REVISION
    finally:
        engine.dispose()

    _alembic_upgrade(monkeypatch, database_url)

    upgraded = create_engine(database_url)
    try:
        assert verify_postgres_schema(upgraded) == repository_heads()[0]
        assert "data_migration_runs" in inspect(upgraded).get_table_names(schema="public")
    finally:
        upgraded.dispose()


def test_nonempty_unversioned_database_is_rejected(
    postgres_database_factory,
    monkeypatch,
):
    database_url = postgres_database_factory()
    engine = create_engine(database_url)
    try:
        with engine.begin() as connection:
            connection.execute(text("CREATE TABLE preexisting_data (id integer primary key)"))
    finally:
        engine.dispose()

    with pytest.raises(PostgresSchemaError, match="not empty.*no Alembic revision"):
        _alembic_upgrade(monkeypatch, database_url)

    unchanged = create_engine(database_url)
    try:
        assert set(inspect(unchanged).get_table_names(schema="public")) == {"preexisting_data"}
    finally:
        unchanged.dispose()
