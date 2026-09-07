"""Database URL resolution for SQLite (dev) and PostgreSQL (production)."""

from __future__ import annotations

import os
from urllib.parse import quote_plus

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


def is_postgres_url(url: str) -> bool:
    return url.startswith("postgresql") or url.startswith("postgres+")


def build_postgres_url(
    *,
    user: str,
    password: str,
    host: str,
    port: str | int,
    database: str,
) -> str:
    safe_user = quote_plus(user)
    safe_password = quote_plus(password)
    return f"postgresql+psycopg2://{safe_user}:{safe_password}@{host}:{port}/{database}"


def engine_kwargs(url: str) -> dict:
    """Pool settings for server databases; empty for SQLite."""
    if is_postgres_url(url):
        return {
            "pool_pre_ping": True,
            "pool_size": int(os.getenv("DB_POOL_SIZE", "5")),
            "max_overflow": int(os.getenv("DB_MAX_OVERFLOW", "10")),
        }
    return {}
