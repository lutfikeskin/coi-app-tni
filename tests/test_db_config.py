from pathlib import Path

import pytest

from core.database import init_db, init_sqlite_db
from core.db_config import (
    alembic_config_url,
    engine_kwargs,
    is_postgres_url,
    resolve_database_url,
)


def test_init_sqlite_db_ignores_ambient_database_url_and_sqlite_db_path(monkeypatch, tmp_path):
    monkeypatch.setenv(
        "DATABASE_URL", "postgresql+psycopg2://nobody:secret@127.0.0.1:1/unreachable"
    )
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "other.db"))
    database_path = tmp_path / "explicit.db"

    engine = init_sqlite_db(database_path)
    try:
        assert engine.dialect.name == "sqlite"
        assert Path(engine.url.database).resolve() == database_path.resolve()
        assert database_path.exists()
        assert not (tmp_path / "other.db").exists()
    finally:
        engine.dispose()

    url_engine = init_sqlite_db(f"sqlite:///{tmp_path / 'from-url.db'}")
    try:
        assert Path(url_engine.url.database).resolve() == (tmp_path / "from-url.db").resolve()
    finally:
        url_engine.dispose()


@pytest.mark.parametrize(
    "target", ["", "postgresql+psycopg2://nobody:secret@127.0.0.1:1/unreachable", "mysql://x/y"]
)
def test_init_sqlite_db_rejects_non_sqlite_targets(target):
    with pytest.raises(ValueError, match="SQLite") as caught:
        init_sqlite_db(target)
    assert "secret" not in str(caught.value)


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


def test_postgres_engines_hide_bound_parameters_in_errors():
    # Error text otherwise quotes searched names, VINs, policy numbers and chat text.
    assert engine_kwargs("postgresql+psycopg2://u:p@localhost/db")["hide_parameters"] is True
    assert "hide_parameters" not in engine_kwargs("sqlite:///x.db")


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


def test_alembic_receives_urls_with_encoded_passwords_intact():
    # alembic/env.py hands the URL to Alembic's configparser-backed Config,
    # which reads "%" as interpolation; an encoded "@" in a password (%40)
    # used to fail migrations with "invalid interpolation syntax".
    from alembic.config import Config

    url = "postgresql+psycopg2://coi_app:p%40ss%25word@postgres.internal:5432/coi_app"
    config = Config()
    config.set_main_option("sqlalchemy.url", alembic_config_url(url))

    assert config.get_main_option("sqlalchemy.url") == url
    assert config.get_section(config.config_ini_section)["sqlalchemy.url"] == url
    with pytest.raises(ValueError, match="interpolation"):
        Config().set_main_option("sqlalchemy.url", url)
