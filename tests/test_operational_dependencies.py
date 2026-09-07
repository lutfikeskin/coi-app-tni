from __future__ import annotations

import pytest

from scripts import check_operational_dependencies as checks


def _env(*, app_env: str = "production") -> dict[str, str]:
    return {
        "APP_ENV": app_env,
        "SERVICE_ROLE": "web",
        "WEB_FORWARDED_ALLOW_IPS": "127.0.0.1",
        "DATABASE_URL": "postgresql+psycopg2://user:password@db.example/coi",
        "REDIS_URL": "redis://:password@redis.example:6379/0",
        "WEB_S3_BUCKET": "private-bucket",
        "WEB_S3_ENDPOINT_URL": "https://objects.example",
        "WEB_S3_ACCESS_KEY": "access",
        "WEB_S3_SECRET_KEY": "secret",
    }


def test_configuration_requires_production_unless_explicit_rehearsal():
    result = checks._configuration_result(_env(app_env="development"), allow_non_production=False)
    assert result.status == "FAIL"
    assert "APP_ENV" in result.detail

    result = checks._configuration_result(_env(app_env="development"), allow_non_production=True)
    assert result.status == "PASS"

    result = checks._configuration_result(_env(app_env="prodution"), allow_non_production=True)
    assert result.status == "FAIL"


def test_configuration_requires_postgres_redis_and_s3(monkeypatch):
    monkeypatch.setattr(checks, "_production_policy_accepts", lambda env: True)
    env = _env()
    del env["DATABASE_URL"]
    del env["REDIS_URL"]
    del env["WEB_S3_BUCKET"]
    result = checks._configuration_result(env, allow_non_production=False)
    assert result.status == "FAIL"
    assert result.detail == "required settings invalid: DATABASE_URL, REDIS_URL, WEB_S3_BUCKET"


def test_default_run_is_read_only_and_requires_exercise(monkeypatch, capsys):
    calls: list[str] = []
    monkeypatch.setattr(checks, "_production_policy_accepts", lambda env: True)
    monkeypatch.setattr(checks, "_check_postgres", lambda url, timeout: calls.append("postgres") or checks._result("postgres", "PASS", "ok"))
    monkeypatch.setattr(checks, "_check_redis", lambda url, timeout: calls.append("redis") or checks._result("redis", "PASS", "ok"))
    monkeypatch.setattr(checks, "_check_s3_readonly", lambda env, timeout: calls.append("s3_read") or checks._result("s3_read", "PASS", "ok"))
    monkeypatch.setattr(checks, "_check_s3_exercise", lambda env, timeout: pytest.fail("S3 mutation must be gated"))
    monkeypatch.setattr(checks, "_check_celery_exercise", lambda timeout: pytest.fail("dispatch must be gated"))

    results = checks.run_checks(_env(), exercise=False, allow_non_production=False, timeout=1)
    assert calls == ["postgres", "redis", "s3_read"]
    assert checks._exit_code(results) == 2
    output_names = {item.name for item in results if item.status == "SKIP"}
    assert output_names == {"s3_exercise", "celery_exercise"}


def test_exercise_runs_s3_and_celery_only_after_read_checks(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(checks, "_production_policy_accepts", lambda env: True)
    monkeypatch.setattr(checks, "_check_postgres", lambda url, timeout: checks._result("postgres", "PASS", "ok"))
    monkeypatch.setattr(checks, "_check_redis", lambda url, timeout: checks._result("redis", "PASS", "ok"))
    monkeypatch.setattr(checks, "_check_s3_readonly", lambda env, timeout: checks._result("s3_read", "PASS", "ok"))
    monkeypatch.setattr(checks, "_check_s3_exercise", lambda env, timeout: calls.append("s3_exercise") or checks._result("s3_exercise", "PASS", "ok"))
    monkeypatch.setattr(checks, "_check_celery_exercise", lambda timeout: calls.append("celery_exercise") or checks._result("celery_exercise", "PASS", "ok"))

    results = checks.run_checks(_env(), exercise=True, allow_non_production=False, timeout=1)
    assert calls == ["s3_exercise", "celery_exercise"]
    assert checks._exit_code(results) == 0


class _FakeBody:
    def read(self, size):
        assert size == len(checks._SMOKE_BODY) + 1
        return checks._SMOKE_BODY

    def close(self):
        pass


class _FakeS3:
    def __init__(self):
        self.calls: list[tuple[str, str]] = []

    def put_object(self, *, Bucket, Key, Body, ContentType):
        self.calls.append(("put", Key))
        assert Body == checks._SMOKE_BODY

    def get_object(self, *, Bucket, Key):
        self.calls.append(("get", Key))
        return {"Body": _FakeBody()}

    def delete_object(self, *, Bucket, Key):
        self.calls.append(("delete", Key))

    def close(self):
        pass


def test_s3_exercise_uses_one_uuid_key_and_cleans_it(monkeypatch):
    client = _FakeS3()
    monkeypatch.setattr(checks, "_s3_client", lambda env, timeout: client)
    result = checks._check_s3_exercise(_env(), timeout=1)
    assert result.status == "PASS"
    assert [operation for operation, _ in client.calls] == ["put", "get", "delete"]
    keys = {key for _, key in client.calls}
    assert len(keys) == 1
    assert next(iter(keys)).startswith("artifacts/__operational_smoke__/")


def test_s3_exercise_reports_failure_without_exposing_exception(monkeypatch):
    class BrokenS3(_FakeS3):
        def get_object(self, *, Bucket, Key):
            raise RuntimeError("secret endpoint and policy number must not print")

    client = BrokenS3()
    monkeypatch.setattr(checks, "_s3_client", lambda env, timeout: client)
    result = checks._check_s3_exercise(_env(), timeout=1)
    assert result.status == "FAIL"
    assert "secret" not in result.detail.lower()
    assert "policy" not in result.detail.lower()


def test_celery_exercise_is_content_free_and_forgets_result(monkeypatch):
    observed: list[str] = []

    class FakeResult:
        def get(self, *, timeout, propagate):
            assert timeout == 1
            assert propagate is True
            return True

        def forget(self):
            observed.append("forget")

    class FakeTask:
        def apply_async(self, *args, **kwargs):
            assert args == ()
            assert kwargs == {}
            observed.append("dispatch")
            return FakeResult()

    monkeypatch.setattr(checks, "_operational_smoke_task", lambda: FakeTask())
    monkeypatch.setattr(checks, "_configure_celery_timeouts", lambda timeout: None)
    result = checks._check_celery_exercise(1)
    assert result.status == "PASS"
    assert observed == ["dispatch", "forget"]


def test_cli_rejects_unbounded_timeout():
    with pytest.raises(SystemExit):
        checks.main(["--timeout", "31"])


def test_shared_production_policy_is_required():
    env = _env()
    assert checks._configuration_result(env, allow_non_production=False).status == "PASS"
    del env["SERVICE_ROLE"]
    assert checks._configuration_result(env, allow_non_production=False).status == "FAIL"


def test_cli_runs_directly_and_rejects_config_without_exposing_secrets():
    import os
    import subprocess
    import sys
    from pathlib import Path

    env = dict(os.environ, APP_ENV="production", SERVICE_ROLE="web", DATABASE_URL="invalid-sensitive-value")
    result = subprocess.run(
        [sys.executable, str(Path(checks.__file__).resolve())],
        env=env, capture_output=True, text=True, timeout=15,
    )
    assert result.returncode == 1
    assert "configuration" in result.stdout
    assert "invalid-sensitive-value" not in result.stdout + result.stderr
