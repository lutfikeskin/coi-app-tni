"""Database URL resolution for SQLite (dev) and PostgreSQL (production)."""

from __future__ import annotations

import os

from core.platform.production import application_environment, require_postgres_url


def resolve_database_url(db_name: str = "insurance_data.db") -> str:
    """Return SQLAlchemy URL from DATABASE_URL or a local SQLite file."""
    explicit = (os.getenv("DATABASE_URL") or "").strip()
    if application_environment(os.environ) == "production":
        require_postgres_url(explicit)
    if explicit:
        return explicit

    sqlite_path = (os.getenv("SQLITE_DB_PATH") or db_name).strip() or db_name
    if sqlite_path.startswith("sqlite:"):
        return sqlite_path
    return f"sqlite:///{sqlite_path}"


def alembic_config_url(url: str) -> str:
    """The URL as Alembic's configparser-backed Config must receive it.

    Config interpolates ``%``, so a URL-encoded password (``p%40ss``) fails
    with "invalid interpolation syntax" unless each ``%`` is doubled.
    """
    return url.replace("%", "%%")


def is_postgres_url(url: str) -> bool:
    return url.startswith(("postgresql", "postgres+"))


def engine_kwargs(url: str) -> dict:
    """Pool settings for server databases; empty for SQLite.

    ``hide_parameters`` keeps bound values (names, VINs, policy numbers, chat
    text) out of database error messages, and so out of logs.
    """
    if is_postgres_url(url):
        return {
            "pool_pre_ping": True,
            "hide_parameters": True,
            "pool_size": int(os.getenv("DB_POOL_SIZE", "5")),
            "max_overflow": int(os.getenv("DB_MAX_OVERFLOW", "10")),
        }
    return {}
