from pathlib import Path

from core.database import init_db
from core.db_config import build_postgres_url, engine_kwargs, is_postgres_url, resolve_database_url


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


def test_build_postgres_url_escapes_credentials():
    assert build_postgres_url(
        user="coi user",
        password="p@ss/word",
        host="localhost",
        port=5432,
        database="coi_app",
    ) == "postgresql+psycopg2://coi+user:p%40ss%2Fword@localhost:5432/coi_app"


def test_init_db_honors_sqlite_db_path(monkeypatch, tmp_path):
    database_path = tmp_path / "configured" / "coi.db"
    database_path.parent.mkdir()
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("SQLITE_DB_PATH", str(database_path))

    engine = init_db("ignored.db")
    try:
        engine_database = engine.url.database
        assert engine_database is not None
        assert Path(engine_database).resolve() == database_path.resolve()
        assert database_path.exists()
    finally:
        engine.dispose()
