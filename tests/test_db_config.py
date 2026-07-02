import os

from core.db_config import engine_kwargs, is_postgres_url, resolve_database_url


def test_resolve_database_url_defaults_to_sqlite(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("SQLITE_DB_PATH", raising=False)
    url = resolve_database_url("insurance_data.db")
    assert url.endswith("insurance_data.db")
    assert not is_postgres_url(url)


def test_resolve_database_url_uses_env(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg2://u:p@localhost/db")
    assert resolve_database_url() == "postgresql+psycopg2://u:p@localhost/db"
    assert is_postgres_url(resolve_database_url())
    assert engine_kwargs(resolve_database_url())["pool_pre_ping"] is True
