from dataclasses import replace
from unittest.mock import Mock

import pytest

from core.platform.artifact_storage import ArtifactStorageSettings, build_artifact_store
from core.platform.production import validate_production_environment


@pytest.fixture
def production_env():
    return {
        "APP_ENV": "production",
        "SERVICE_ROLE": "web",
        "DATABASE_URL": "postgresql+psycopg2://app:secret@database/app",
        "REDIS_URL": "redis://redis:6379/0",
        "WEB_S3_BUCKET": "private-artifacts",
        "WEB_S3_ENDPOINT_URL": "https://storage.example.test",
        "WEB_FORWARDED_ALLOW_IPS": "127.0.0.1",
    }


@pytest.mark.parametrize("role", ["web", "worker", "scheduler"])
def test_valid_production_roles(production_env, role):
    production_env["SERVICE_ROLE"] = role
    validate_production_environment(production_env, role=role)


@pytest.mark.parametrize("name,value", [
    ("APP_ENV", "prodution"),
    ("SERVICE_ROLE", ""),
    ("SERVICE_ROLE", "other"),
    ("DATABASE_URL", ""),
    ("DATABASE_URL", "sqlite:///local.db"),
    ("DATABASE_URL", "postgresql-pretend://user:secret@db/app"),
    ("REDIS_URL", ""),
    ("REDIS_URL", "https://user:secret@redis"),
    ("REDIS_URL", "redis://user:secret@redis:bad"),
    ("WEB_S3_BUCKET", ""),
    ("WEB_S3_ENDPOINT_URL", "http://storage.example.test"),
    ("WEB_S3_ENDPOINT_URL", "https://user:secret@storage.example.test"),
    ("WEB_FORWARDED_ALLOW_IPS", ""),
])
def test_invalid_config_names_setting_without_leaking_values(production_env, name, value):
    production_env[name] = value
    with pytest.raises(ValueError, match=name) as caught:
        validate_production_environment(production_env)
    assert "secret" not in str(caught.value)
    assert caught.value.__cause__ is None


def test_role_mismatch_is_rejected(production_env):
    with pytest.raises(ValueError, match="entry point"):
        validate_production_environment(production_env, role="worker")


def test_s3_default_credential_chain_is_allowed_but_partial_pair_is_not(production_env):
    production_env.pop("WEB_S3_ENDPOINT_URL")
    validate_production_environment(production_env)
    production_env["WEB_S3_ACCESS_KEY"] = "access-only"
    with pytest.raises(ValueError, match="together"):
        validate_production_environment(production_env)


@pytest.mark.parametrize("environment", ["development", "test"])
def test_local_environments_do_not_require_services(environment):
    validate_production_environment({"APP_ENV": environment})


def test_production_database_resolution_cannot_create_sqlite(monkeypatch):
    from core.db_config import resolve_database_url

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ValueError, match="DATABASE_URL"):
        resolve_database_url()


def test_runtime_rejects_bad_config_before_database_or_storage_clients(monkeypatch):
    from core.platform.runtime import AppRuntime

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("SERVICE_ROLE", "worker")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    database = Mock(side_effect=AssertionError("must not construct database"))
    monkeypatch.setattr("core.platform.runtime.get_db_engine", database)
    with pytest.raises(ValueError, match="DATABASE_URL"):
        AppRuntime()
    database.assert_not_called()


def test_web_rejects_effective_production_settings_before_clients(monkeypatch):
    from web.app import _build_runtime
    from web.settings import WebSettings

    monkeypatch.setenv("SERVICE_ROLE", "web")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    settings = WebSettings(environment="production", public_origin="https://app.test", allowed_hosts=("app.test",))
    with pytest.raises(ValueError, match="DATABASE_URL"):
        _build_runtime(settings)


def test_celery_does_not_fall_back_to_local_redis(monkeypatch, production_env):
    from worker.celery_app import _broker_url

    for name, value in production_env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("REDIS_URL", raising=False)
    with pytest.raises(ValueError, match="REDIS_URL"):
        _broker_url()


def test_production_storage_rejects_filesystem_and_memory(tmp_path):
    for path in ("", str(tmp_path)):
        with pytest.raises(ValueError, match="WEB_S3_BUCKET"):
            build_artifact_store(ArtifactStorageSettings(environment="production", artifact_dir=path))


def test_web_and_worker_construct_same_storage(monkeypatch):
    import boto3
    from core.platform.runtime import build_default_artifact_store
    from web.app import _build_artifact_store
    from web.settings import WebSettings

    client = Mock()
    monkeypatch.setattr(boto3, "client", client)
    settings = WebSettings(environment="development", public_origin="http://app.test", allowed_hosts=("app.test",), s3_bucket="bucket", s3_prefix="same-prefix", s3_endpoint_url="http://minio:9000", s3_access_key="test-key", s3_secret_key="test-secret")
    for name in ArtifactStorageSettings.__dataclass_fields__:
        if name != "environment":
            monkeypatch.setenv("WEB_" + name.upper(), getattr(settings, name))
    web_store = _build_artifact_store(settings)
    web_call = client.call_args
    worker_store = build_default_artifact_store()
    assert client.call_args == web_call
    assert type(worker_store) is type(web_store)


def test_development_memory_and_file_storage_still_work(tmp_path):
    from core.application.artifact_storage import InMemoryArtifactStore
    from core.application.artifact_storage_fs import FileSystemArtifactStore

    settings = ArtifactStorageSettings()
    assert isinstance(build_artifact_store(settings), InMemoryArtifactStore)
    assert isinstance(build_artifact_store(replace(settings, artifact_dir=str(tmp_path))), FileSystemArtifactStore)


def test_blank_storage_defaults_match_http_settings():
    from web.settings import WebSettings

    env = {"WEB_S3_REGION": "  ", "WEB_S3_PREFIX": "  "}
    worker = ArtifactStorageSettings.from_env(env)
    web = WebSettings.from_env(env)
    assert worker.s3_region == web.s3_region == "us-east-1"
    assert worker.s3_prefix == web.s3_prefix == "artifacts"


@pytest.mark.parametrize("script", ["railway-start.sh", "railway-predeploy.sh"])
def test_deployment_scripts_require_explicit_environment(script):
    import os
    from pathlib import Path
    import shutil
    import subprocess

    shell = shutil.which("bash") or shutil.which("sh")
    if shell is None and Path("C:/Program Files/Git/bin/bash.exe").exists():
        shell = "C:/Program Files/Git/bin/bash.exe"
    if shell is None:
        pytest.skip("POSIX shell is unavailable")
    env = dict(os.environ)
    env.pop("APP_ENV", None)
    result = subprocess.run([shell, "scripts/" + script], env=env, capture_output=True, text=True, timeout=10)
    assert result.returncode != 0
    assert "Set APP_ENV explicitly" in result.stderr
