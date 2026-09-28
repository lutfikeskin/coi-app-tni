"""Guards that keep the PostgreSQL fixtures away from shared databases."""

from __future__ import annotations

import pytest

from tests.conftest import (
    DISPOSABLE_DATABASE_RULE,
    assert_disposable_postgres_url,
    is_disposable_postgres_url,
)


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg2://app:secret@db.example.test:5432/coi_pytest_abc123",
        "postgresql+psycopg2://app:secret@db.example.test:5432/coi_app_test",
        "postgresql+psycopg2://app:secret@localhost:5432/coi_app",
        "postgresql+psycopg2://app:secret@127.0.0.1:5432/coi_app",
        "postgresql+psycopg2://app:secret@[::1]:5432/coi_app",
        "postgresql+psycopg2:///postgres",
        "postgresql+psycopg2:///postgres?host=/var/run/postgresql",
        "postgresql+psycopg2:///postgres?host=localhost",
    ],
)
def test_disposable_urls_are_accepted(url):
    assert is_disposable_postgres_url(url, env={}) is True
    assert_disposable_postgres_url(url, setting="DATABASE_URL", env={})


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg2://app:secret@db.example.test:5432/coi_app",
        "postgresql+psycopg2://app:secret@db.example.test:5432/production",
        "postgresql+psycopg2://app:secret@db.example.test:5432/test_coi",
        "not a url at all",
        "",
    ],
)
def test_shared_or_unparseable_urls_are_refused(url):
    assert is_disposable_postgres_url(url, env={}) is False
    with pytest.raises(pytest.fail.Exception) as caught:
        assert_disposable_postgres_url(url, setting="DATABASE_URL", env={})
    message = str(caught.value)
    assert "DATABASE_URL" in message
    assert DISPOSABLE_DATABASE_RULE in message
    assert "secret" not in message
    assert "db.example.test" not in message


def test_explicit_allow_any_overrides_the_rule():
    url = "postgresql+psycopg2://app:secret@db.example.test:5432/coi_app"
    assert is_disposable_postgres_url(url, env={"COI_POSTGRES_TESTS_ALLOW_ANY": "1"}) is True
    assert is_disposable_postgres_url(url, env={"COI_POSTGRES_TESTS_ALLOW_ANY": "true"}) is False


def test_guard_reads_process_environment_by_default(monkeypatch):
    url = "postgresql+psycopg2://app:secret@db.example.test:5432/coi_app"
    monkeypatch.delenv("COI_POSTGRES_TESTS_ALLOW_ANY", raising=False)
    assert is_disposable_postgres_url(url) is False
    monkeypatch.setenv("COI_POSTGRES_TESTS_ALLOW_ANY", "1")
    assert is_disposable_postgres_url(url) is True


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg2:///postgres?host=shared-db.example.com",
        "postgresql+psycopg2:///postgres?hostaddr=10.0.0.5",
        "postgresql+psycopg2:///postgres?host=localhost&host=shared-db.example.com",
        "postgresql+psycopg2:///postgres?host=/var/run/postgresql,shared-db.example.com",
        "postgresql+psycopg2:///postgres?hostaddr=127.0.0.1,10.0.0.5",
        "postgresql+psycopg2://user:pass@localhost/postgres?host=shared-db.example.com",
        "postgresql+psycopg2://user:pass@127.0.0.1:5432/coi_app?hostaddr=10.0.0.5",
    ],
)
def test_query_string_hosts_do_not_pass_as_local_sockets(url):
    assert is_disposable_postgres_url(url, env={}) is False
