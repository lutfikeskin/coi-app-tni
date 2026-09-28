"""The E2E server environment must not inherit service configuration."""

from __future__ import annotations

from tests.e2e.support.server_env import server_env


def test_server_env_drops_service_settings_and_keeps_process_plumbing(monkeypatch):
    monkeypatch.setenv("PATH", "C:/fake/bin")
    monkeypatch.setenv("WEB_S3_BUCKET", "production-artifacts")
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg2://app:secret@db/prod")
    monkeypatch.setenv("REDIS_URL", "rediss://redis:6380/0")
    monkeypatch.setenv("GEMINI_API_KEY", "not-a-real-key")
    monkeypatch.setenv("BITRIX_WEBHOOK_URL", "https://bitrix.example.test/hook")
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_SECRET", "not-a-real-secret")
    monkeypatch.setenv("GMAIL_TOKEN_ENCRYPTION_KEY", "not-a-real-fernet-key")
    monkeypatch.setenv("TELEMETRY_HASH_SALT", "not-a-real-salt")
    monkeypatch.setenv("PLAYWRIGHT_BROWSER_CHANNEL", "msedge")

    env = server_env(APP_ENV="development", SQLITE_DB_PATH="C:/tmp/e2e.db")

    assert env["PATH"] == "C:/fake/bin"
    assert env["PLAYWRIGHT_BROWSER_CHANNEL"] == "msedge"
    assert env["APP_ENV"] == "development"
    assert env["SQLITE_DB_PATH"] == "C:/tmp/e2e.db"
    for name in (
        "WEB_S3_BUCKET",
        "DATABASE_URL",
        "REDIS_URL",
        "GEMINI_API_KEY",
        "BITRIX_WEBHOOK_URL",
        "GOOGLE_OAUTH_CLIENT_SECRET",
        "GMAIL_TOKEN_ENCRYPTION_KEY",
        "TELEMETRY_HASH_SALT",
    ):
        assert name not in env


def test_server_env_overrides_win_and_are_strings():
    env = server_env(WEB_MUTATION_RATE_LIMIT=1000)
    assert env["WEB_MUTATION_RATE_LIMIT"] == "1000"
