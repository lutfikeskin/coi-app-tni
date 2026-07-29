"""Alembic-owned PostgreSQL bootstrap and runtime revision checks."""

from __future__ import annotations

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection, Engine

BASELINE_REVISION = "m9n0o1p2q3r4"
BASELINE_PATH = (
    Path(__file__).resolve().parents[1]
    / "alembic"
    / f"postgres_baseline_{BASELINE_REVISION}.sql"
)


class PostgresSchemaError(RuntimeError):
    """Raised when PostgreSQL is empty, unversioned, or behind repository head."""


def repository_heads() -> tuple[str, ...]:
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    return tuple(ScriptDirectory.from_config(config).get_heads())


def current_revision(connection: Connection) -> str | None:
    tables = set(inspect(connection).get_table_names(schema="public"))
    if "alembic_version" not in tables:
        return None
    return connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one_or_none()


def bootstrap_empty_postgres(connection: Connection) -> bool:
    """Apply the m9 schema snapshot only to an exactly empty PostgreSQL schema."""
    if connection.dialect.name != "postgresql":
        return False
    connection.execute(
        text("SELECT pg_advisory_xact_lock(hashtext('coi_app_alembic_bootstrap'))")
    )
    inspector = inspect(connection)
    tables = set(inspector.get_table_names(schema="public"))
    if "alembic_version" in tables:
        return False
    other_objects = (
        inspector.get_view_names(schema="public")
        or inspector.get_materialized_view_names(schema="public")
        or inspector.get_sequence_names(schema="public")
    )
    if tables or other_objects:
        raise PostgresSchemaError(
            "PostgreSQL public schema is not empty but has no Alembic revision. "
            "Use a fresh empty database; automatic stamping is intentionally refused."
        )
    sql = "\n".join(
        line
        for line in BASELINE_PATH.read_text(encoding="utf-8").splitlines()
        if not line.startswith("\\")
    )
    connection.exec_driver_sql(sql)
    connection.execute(
        text("INSERT INTO public.alembic_version (version_num) VALUES (:revision)"),
        {"revision": BASELINE_REVISION},
    )
    connection.exec_driver_sql("SET search_path TO public")
    return True


def verify_postgres_schema(engine: Engine) -> str:
    """Require a PostgreSQL database at the sole repository Alembic head."""
    if engine.dialect.name != "postgresql":
        raise PostgresSchemaError("PostgreSQL schema verification requires a PostgreSQL engine.")
    heads = repository_heads()
    if len(heads) != 1:
        raise PostgresSchemaError(f"Repository has {len(heads)} Alembic heads; expected exactly one.")
    with engine.connect() as connection:
        revision = current_revision(connection)
    if revision is None:
        raise PostgresSchemaError(
            "PostgreSQL is not initialized. Run `python -m alembic upgrade head` first."
        )
    if revision != heads[0]:
        raise PostgresSchemaError(
            f"PostgreSQL revision {revision} does not match required head {heads[0]}. "
            "Run `python -m alembic upgrade head`."
        )
    return revision
