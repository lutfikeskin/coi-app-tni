from unittest.mock import Mock

import pytest

from core.platform.artifact_storage import ArtifactStorageSettings, build_artifact_store
from core.platform.production import validate_production_environment


@pytest.fixture
def production_env():
    return {
        "APP_ENV": "production",
        "SERVICE_ROLE": "web",
        "DATABASE_URL": "postgresql+psycopg2://app:secret@database/app?sslmode=require",
        "REDIS_URL": "rediss://redis:6379/0",
        "WEB_S3_BUCKET": "private-artifacts",
        "WEB_S3_ENDPOINT_URL": "https://storage.example.test",
        "WEB_FORWARDED_ALLOW_IPS": "127.0.0.1",
        "TELEMETRY_HASH_SALT": "unit-test-salt-0123456789abcdef0123456789",
        "MALWARE_SCANNER_URL": "tcp://clamd.internal:3310",
    }


@pytest.mark.parametrize("role", ["web", "worker", "scheduler"])
def test_valid_production_roles(production_env, role):
    production_env["SERVICE_ROLE"] = role
    validate_production_environment(production_env, role=role)


@pytest.mark.parametrize(
    "name,value",
    [
        ("APP_ENV", "prodution"),
        ("SERVICE_ROLE", ""),
        ("SERVICE_ROLE", "other"),
        ("DATABASE_URL", ""),
        ("DATABASE_URL", "sqlite:///local.db"),
        ("DATABASE_URL", "postgresql-pretend://user:secret@db/app"),
        ("DATABASE_URL", "postgresql+psycopg2://user:secret@db.example.test/app"),
        ("DATABASE_URL", "postgresql+psycopg2://user:secret@db.example.test/app?sslmode=prefer"),
        ("DATABASE_URL", "postgresql+psycopg2://user:secret@db.example.test/app?sslmode=disable"),
        ("REDIS_URL", ""),
        ("REDIS_URL", "https://user:secret@redis"),
        ("REDIS_URL", "redis://user:secret@redis:bad"),
        ("REDIS_URL", "redis://user:secret@redis.example.test:6379/0"),
        ("TELEMETRY_HASH_SALT", ""),
        ("TELEMETRY_HASH_SALT", "secret-but-short"),
        ("MALWARE_SCANNER_URL", ""),
        ("MALWARE_SCANNER_URL", "http://user:secret@clamd.internal:3310"),
        ("MALWARE_SCANNER_URL", "tcp://clamd.internal:notaport"),
        ("WEB_S3_BUCKET", ""),
        ("WEB_S3_ENDPOINT_URL", "http://storage.example.test"),
        ("WEB_S3_ENDPOINT_URL", "https://user:secret@storage.example.test"),
        ("WEB_FORWARDED_ALLOW_IPS", ""),
    ],
)
def test_invalid_config_names_setting_without_leaking_values(production_env, name, value):
    production_env[name] = value
    with pytest.raises(ValueError, match=name) as caught:
        validate_production_environment(production_env)
    assert "secret" not in str(caught.value)
    assert caught.value.__cause__ is None


def test_scheduler_refuses_the_retired_utc_bitrix_hour(production_env):
    production_env["BITRIX_FULL_SYNC_HOUR_UTC"] = "8"
    # Only the scheduler reads the schedule.
    validate_production_environment(production_env, role="web")

    production_env["SERVICE_ROLE"] = "scheduler"
    with pytest.raises(ValueError, match="BITRIX_FULL_SYNC_HOUR "):
        validate_production_environment(production_env, role="scheduler")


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


@pytest.mark.parametrize(
    "database_url,redis_url",
    [
        (
            "postgresql+psycopg2://app:secret@postgres.railway.internal:5432/railway",
            "redis://default:secret@redis.railway.internal:6379/0",
        ),
        (
            "postgresql+psycopg2://app:secret@db.internal/app",
            "redis://redis.internal:6379/0",
        ),
    ],
)
def test_private_network_hosts_may_use_plaintext_transports(
    production_env, database_url, redis_url
):
    production_env["DATABASE_URL"] = database_url
    production_env["REDIS_URL"] = redis_url
    validate_production_environment(production_env)


def test_private_network_object_storage_may_use_http(production_env):
    production_env["WEB_S3_ENDPOINT_URL"] = "http://minio.internal:9000"
    validate_production_environment(production_env)


def test_public_object_storage_endpoint_must_use_https(production_env):
    production_env["WEB_S3_ENDPOINT_URL"] = "http://storage.example.net:9000"
    with pytest.raises(ValueError, match="WEB_S3_ENDPOINT_URL"):
        validate_production_environment(production_env)
    production_env["ALLOW_PLAINTEXT_PRIVATE_NETWORK"] = "1"
    validate_production_environment(production_env)


def test_plaintext_override_is_explicit_and_exact(production_env):
    production_env["DATABASE_URL"] = "postgresql+psycopg2://app:secret@db.example.test/app"
    production_env["REDIS_URL"] = "redis://redis.example.test:6379/0"
    with pytest.raises(ValueError, match="ALLOW_PLAINTEXT_PRIVATE_NETWORK"):
        validate_production_environment(production_env)
    production_env["ALLOW_PLAINTEXT_PRIVATE_NETWORK"] = "true"
    with pytest.raises(ValueError, match="DATABASE_URL"):
        validate_production_environment(production_env)
    production_env["ALLOW_PLAINTEXT_PRIVATE_NETWORK"] = "1"
    validate_production_environment(production_env)


@pytest.mark.parametrize("mode", ["require", "verify-ca", "verify-full"])
def test_every_tls_sslmode_is_accepted(production_env, mode):
    production_env["DATABASE_URL"] = (
        f"postgresql+psycopg2://app:secret@db.example.test/app?sslmode={mode}"
    )
    validate_production_environment(production_env)


def test_telemetry_salt_error_does_not_echo_the_value(production_env):
    production_env["TELEMETRY_HASH_SALT"] = "secret-but-short"
    with pytest.raises(ValueError, match="TELEMETRY_HASH_SALT") as caught:
        validate_production_environment(production_env)
    assert "secret" not in str(caught.value)
    assert "32" in str(caught.value)


def test_production_requires_a_scanner_or_an_explicit_allow_all_acceptance(production_env):
    production_env.pop("MALWARE_SCANNER_URL")
    with pytest.raises(ValueError) as caught:
        validate_production_environment(production_env)
    message = str(caught.value)
    assert "MALWARE_SCANNER_URL" in message
    assert "MALWARE_SCAN_ACCEPT_ALLOW_ALL" in message
    production_env["MALWARE_SCAN_ACCEPT_ALLOW_ALL"] = "yes"
    with pytest.raises(ValueError, match="MALWARE_SCAN_ACCEPT_ALLOW_ALL"):
        validate_production_environment(production_env)
    production_env["MALWARE_SCAN_ACCEPT_ALLOW_ALL"] = "1"
    validate_production_environment(production_env)


@pytest.mark.parametrize("timeout", ["0", "-5", "soon"])
def test_scanner_timeout_is_validated_at_startup(production_env, timeout):
    production_env["MALWARE_SCANNER_TIMEOUT_SECONDS"] = timeout
    with pytest.raises(ValueError, match="MALWARE_SCANNER_TIMEOUT_SECONDS"):
        validate_production_environment(production_env)
    production_env["MALWARE_SCANNER_TIMEOUT_SECONDS"] = "15"
    validate_production_environment(production_env)


def test_celery_redis_tls_options_follow_the_scheme():
    import ssl

    from worker.celery_app import _redis_ssl_options

    assert _redis_ssl_options("redis://redis.railway.internal:6379/0") == {}
    assert _redis_ssl_options("rediss://default:secret@redis.example.test:6380/0") == {
        "broker_use_ssl": {"ssl_cert_reqs": ssl.CERT_REQUIRED},
        "redis_backend_use_ssl": {"ssl_cert_reqs": ssl.CERT_REQUIRED},
    }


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
    settings = WebSettings(
        environment="production", public_origin="https://app.test", allowed_hosts=("app.test",)
    )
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
            build_artifact_store(
                ArtifactStorageSettings(environment="production", artifact_dir=path)
            )


def test_blank_storage_defaults_match_http_settings():
    from web.settings import WebSettings

    env = {"WEB_S3_REGION": "  ", "WEB_S3_PREFIX": "  "}
    worker = ArtifactStorageSettings.from_env(env)
    web = WebSettings.from_env(env)
    assert worker.s3_region == web.s3_region == "us-east-1"
    assert worker.s3_prefix == web.s3_prefix == "artifacts"


@pytest.mark.parametrize("script", ["start.sh", "migrate.sh"])
def test_deployment_scripts_require_explicit_environment(script):
    import os
    import shutil
    import subprocess
    from pathlib import Path

    shell = shutil.which("bash") or shutil.which("sh")
    if shell is None and Path("C:/Program Files/Git/bin/bash.exe").exists():
        shell = "C:/Program Files/Git/bin/bash.exe"
    if shell is None:
        pytest.skip("POSIX shell is unavailable")
    env = dict(os.environ)
    env.pop("APP_ENV", None)
    result = subprocess.run(
        [shell, "scripts/" + script],
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode != 0
    assert "Set APP_ENV explicitly" in result.stderr


def test_enabled_assistant_needs_model_and_credential(production_env):
    production_env.update({"AGENT_ENABLED": "true", "AGENT_MODEL": ""})
    with pytest.raises(ValueError, match="AGENT_MODEL"):
        validate_production_environment(production_env)
    production_env["AGENT_MODEL"] = "gemini-model"
    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        validate_production_environment(production_env)
    production_env["GEMINI_API_KEY"] = "configured"
    validate_production_environment(production_env)
    # OpenAI needs its own key; the Gemini key does not count.
    production_env.update({"AGENT_PROVIDER": "openai", "AGENT_MODEL": "gpt-6-luna"})
    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        validate_production_environment(production_env)
    production_env["OPENAI_API_KEY"] = "configured"
    validate_production_environment(production_env)
    production_env.update({"AGENT_PROVIDER": "anthropic", "AGENT_MODEL": "claude-haiku-5-5"})
    with pytest.raises(ValueError, match="ANTHROPIC_API_KEY"):
        validate_production_environment(production_env)
    production_env["ANTHROPIC_API_KEY"] = "configured"
    validate_production_environment(production_env)
    production_env["AGENT_PROVIDER"] = "mistral"
    with pytest.raises(ValueError, match="AGENT_PROVIDER"):
        validate_production_environment(production_env)
    production_env["AGENT_PROVIDER"] = "gemini"
    production_env["AGENT_MAX_REQUESTS"] = "999"
    with pytest.raises(ValueError, match="AGENT_MAX_REQUESTS"):
        validate_production_environment(production_env)
    # A budget below one turn's reservation would refuse every message.
    production_env["AGENT_MAX_REQUESTS"] = "8"
    production_env["AGENT_DAILY_TOKENS"] = "100000"
    with pytest.raises(ValueError, match="AGENT_DAILY_TOKENS"):
        validate_production_environment(production_env)
    # So would a per-user limit below one reservation.
    production_env["AGENT_DAILY_TOKENS"] = "2000000"
    production_env["AGENT_USER_DAILY_TOKENS"] = "100000"
    with pytest.raises(ValueError, match="AGENT_USER_DAILY_TOKENS"):
        validate_production_environment(production_env)


def test_scheduler_does_not_need_malware_scanner_settings(production_env):
    production_env.pop("MALWARE_SCANNER_URL", None)
    production_env.pop("MALWARE_SCAN_ACCEPT_ALLOW_ALL", None)
    production_env["SERVICE_ROLE"] = "scheduler"
    validate_production_environment(production_env)
    production_env["SERVICE_ROLE"] = "worker"
    with pytest.raises(ValueError, match="MALWARE_SCANNER_URL"):
        validate_production_environment(production_env)


@pytest.mark.parametrize("value", ["inf", "nan", "-1", "0"])
def test_non_finite_or_non_positive_scanner_timeouts_are_refused(production_env, value):
    production_env["MALWARE_SCANNER_URL"] = "tcp://clamd.internal:3310"
    production_env["MALWARE_SCANNER_TIMEOUT_SECONDS"] = value
    with pytest.raises(ValueError, match="MALWARE_SCANNER_TIMEOUT_SECONDS"):
        validate_production_environment(production_env)


@pytest.fixture
def bot_env(production_env):
    production_env.update(
        {
            "SERVICE_ROLE": "bitrix-bot",
            "BITRIX_BOT_WEBHOOK_URL": "https://tni.bitrix24.com/rest/7/bot-webhook-secret/",
            "BITRIX_BOT_TOKEN": "bot-token-secret",
            "BITRIX_BOT_ID": "676",
            "WEB_PUBLIC_ORIGIN": "https://ops.example.test",
        }
    )
    return production_env


def test_the_bot_role_needs_its_bitrix_settings_but_no_assistant_while_off(bot_env):
    validate_production_environment(bot_env, role="bitrix-bot")
    for name in ("BITRIX_BOT_WEBHOOK_URL", "BITRIX_BOT_TOKEN", "BITRIX_BOT_ID"):
        missing = {**bot_env, name: ""}
        with pytest.raises(ValueError, match="BITRIX_BOT_WEBHOOK_URL") as caught:
            validate_production_environment(missing, role="bitrix-bot")
        assert "bot-webhook-secret" not in str(caught.value)
    plain = {**bot_env, "BITRIX_BOT_WEBHOOK_URL": "http://tni.bitrix24.com/rest/7/secret/"}
    with pytest.raises(ValueError, match="BITRIX_BOT_WEBHOOK_URL must be an HTTPS") as caught:
        validate_production_environment(plain, role="bitrix-bot")
    assert "secret" not in str(caught.value)
    with pytest.raises(ValueError, match="WEB_PUBLIC_ORIGIN"):
        validate_production_environment({**bot_env, "WEB_PUBLIC_ORIGIN": ""}, role="bitrix-bot")
    with pytest.raises(ValueError, match="does not match"):
        validate_production_environment(bot_env, role="web")


def test_a_running_bot_needs_the_assistant_and_its_key(bot_env):
    bot_env["BITRIX_BOT_ENABLED"] = "true"
    with pytest.raises(ValueError, match="AGENT_ENABLED=true"):
        validate_production_environment(bot_env, role="bitrix-bot")
    bot_env.update({"AGENT_ENABLED": "true", "AGENT_PROVIDER": "openai", "AGENT_MODEL": "m"})
    with pytest.raises(ValueError, match="OPENAI_API_KEY on the bitrix-bot service"):
        validate_production_environment(bot_env, role="bitrix-bot")
    bot_env["OPENAI_API_KEY"] = "configured"
    validate_production_environment(bot_env, role="bitrix-bot")
