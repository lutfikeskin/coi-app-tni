"""run_bitrix_sync must target only an explicit --db-url."""

from __future__ import annotations

import pytest

from scripts import run_bitrix_sync


def test_refuses_to_run_without_db_url(monkeypatch, capsys):
    monkeypatch.setenv(
        "DATABASE_URL", "postgresql+psycopg2://nobody:secret@127.0.0.1:1/unreachable"
    )
    monkeypatch.setenv("BITRIX_WEBHOOK_URL", "https://bitrix.example.test/rest/1/token/")
    with pytest.raises(SystemExit) as caught:
        run_bitrix_sync.main([])
    assert caught.value.code == 2
    err = capsys.readouterr().err
    assert "--db-url" in err
    assert "secret" not in err
    assert "unreachable" not in err


def test_describe_target_hides_credentials_and_query():
    text = run_bitrix_sync.describe_target(
        "postgresql+psycopg2://app:secret@db.example.test:5432/coi?sslmode=require"
    )
    assert text == "postgresql+psycopg2://db.example.test:5432/coi"
    sqlite = run_bitrix_sync.describe_target("sqlite:///C:/tmp/local.db")
    assert sqlite.startswith("sqlite:///") and sqlite.endswith("local.db")


def test_invalid_db_url_is_not_echoed(capsys):
    assert run_bitrix_sync.main(["--db-url", "not a url with secret"]) == 3
    err = capsys.readouterr().err
    assert "--db-url" in err
    assert "secret" not in err


def test_build_engine_rejects_unknown_backends():
    with pytest.raises(ValueError, match="unsupported"):
        run_bitrix_sync.build_engine("mysql://user:secret@db/app")
