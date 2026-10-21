"""Side-effect-free startup checks; errors identify settings, never their values."""

from __future__ import annotations

import os
from collections.abc import Mapping
from urllib.parse import urlsplit

from sqlalchemy.engine import make_url

# Hosts on these suffixes are reached over the platform's private network,
# where the transport is already isolated; everything else must use TLS.
PRIVATE_NETWORK_SUFFIXES = (".railway.internal", ".internal")
PLAINTEXT_OVERRIDE_VAR = "ALLOW_PLAINTEXT_PRIVATE_NETWORK"
POSTGRES_TLS_MODES = frozenset({"require", "verify-ca", "verify-full"})
TELEMETRY_HASH_SALT_MIN_LENGTH = 32
SERVICE_ROLES = frozenset({"web", "worker", "scheduler", "bitrix-bot"})


def application_environment(env: Mapping[str, str]) -> str:
    value = (env.get("APP_ENV") or "development").strip().lower()
    if value not in {"development", "test", "production"}:
        raise ValueError("APP_ENV must be development, test, or production.")
    return value


def _plaintext_allowed(host: str | None, env: Mapping[str, str]) -> bool:
    """Private-network hosts and an explicit override may skip transport TLS."""
    if (env.get(PLAINTEXT_OVERRIDE_VAR) or "").strip() == "1":
        return True
    return (host or "").strip().lower().endswith(PRIVATE_NETWORK_SUFFIXES)


def require_postgres_url(value: str, env: Mapping[str, str] | None = None) -> None:
    source = os.environ if env is None else env
    try:
        url = make_url(value)
        valid = url.get_backend_name() == "postgresql" and bool(url.host and url.database)
    except Exception:
        valid = False
    if not valid:
        raise ValueError("DATABASE_URL must be an explicit PostgreSQL URL in production.") from None
    sslmode = url.query.get("sslmode")
    if isinstance(sslmode, (tuple, list)):
        sslmode = sslmode[-1] if sslmode else None
    if str(sslmode or "").strip().lower() not in POSTGRES_TLS_MODES and not _plaintext_allowed(
        url.host, source
    ):
        raise ValueError(
            "DATABASE_URL must set sslmode=require, verify-ca, or verify-full in production "
            f"unless the host is on the private network or {PLAINTEXT_OVERRIDE_VAR}=1 is set."
        )


def require_redis_url(value: str, env: Mapping[str, str] | None = None) -> None:
    source = os.environ if env is None else env
    try:
        url = urlsplit(value)
        valid = url.scheme in {"redis", "rediss"} and bool(url.hostname)
        _ = url.port
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("REDIS_URL must be an explicit Redis URL in production.") from None
    if url.scheme != "rediss" and not _plaintext_allowed(url.hostname, source):
        raise ValueError(
            "REDIS_URL must use the rediss:// scheme in production unless the host is on the "
            f"private network or {PLAINTEXT_OVERRIDE_VAR}=1 is set."
        )


def validate_production_environment(
    env: Mapping[str, str] | None = None, *, role: str | None = None
) -> None:
    """Validate before opening clients. External permissions require an ops check."""
    source = os.environ if env is None else env
    if application_environment(source) != "production":
        return
    configured_role = (source.get("SERVICE_ROLE") or "").strip()
    if configured_role not in SERVICE_ROLES:
        raise ValueError(
            "SERVICE_ROLE must explicitly be web, worker, scheduler, or bitrix-bot in production."
        )
    if role is not None and configured_role != role:
        raise ValueError("SERVICE_ROLE does not match the process entry point.")
    require_postgres_url((source.get("DATABASE_URL") or "").strip(), source)
    require_redis_url((source.get("REDIS_URL") or "").strip(), source)
    if not (source.get("WEB_S3_BUCKET") or "").strip():
        raise ValueError(
            "WEB_S3_BUCKET is required in production; local artifact storage is not durable."
        )
    access = bool((source.get("WEB_S3_ACCESS_KEY") or "").strip())
    secret = bool((source.get("WEB_S3_SECRET_KEY") or "").strip())
    if access != secret:
        raise ValueError("WEB_S3_ACCESS_KEY and WEB_S3_SECRET_KEY must be supplied together.")
    # An omitted endpoint uses AWS S3 and its default credential chain.
    endpoint = (source.get("WEB_S3_ENDPOINT_URL") or "").strip()
    if endpoint:
        try:
            parsed = urlsplit(endpoint)
            scheme_ok = parsed.scheme == "https" or (
                parsed.scheme == "http" and _plaintext_allowed(parsed.hostname, source)
            )
            valid = (
                scheme_ok
                and bool(parsed.hostname)
                and not (parsed.username or parsed.password or parsed.query or parsed.fragment)
            )
            _ = parsed.port
        except ValueError:
            valid = False
        if not valid:
            raise ValueError(
                "WEB_S3_ENDPOINT_URL must be an HTTPS endpoint without credentials or query "
                "parameters (HTTP only for a private-network host or with "
                f"{PLAINTEXT_OVERRIDE_VAR}=1)."
            ) from None
    if len((source.get("TELEMETRY_HASH_SALT") or "").strip()) < TELEMETRY_HASH_SALT_MIN_LENGTH:
        raise ValueError(
            "TELEMETRY_HASH_SALT must be set to at least "
            f"{TELEMETRY_HASH_SALT_MIN_LENGTH} characters in production."
        )
    # Imported here so this module stays importable without the application layer.
    from core.application.malware_scan import validate_malware_scanner_settings

    if configured_role in {"web", "worker"}:
        validate_malware_scanner_settings(source)
    if configured_role == "web" and not (source.get("WEB_FORWARDED_ALLOW_IPS") or "").strip():
        raise ValueError(
            "WEB_FORWARDED_ALLOW_IPS must explicitly identify trusted proxies in production."
        )
    _validate_assistant(source, configured_role)
    if configured_role == "bitrix-bot":
        _validate_bitrix_bot(source)
    if configured_role == "scheduler" and (source.get("BITRIX_FULL_SYNC_HOUR_UTC") or "").strip():
        # The schedule is in US Eastern time now; a UTC hour must not move silently.
        raise ValueError(
            "BITRIX_FULL_SYNC_HOUR_UTC is no longer read. Set BITRIX_FULL_SYNC_HOUR to the "
            "US Eastern hour (0-23) for the nightly Bitrix sync, then remove "
            "BITRIX_FULL_SYNC_HOUR_UTC."
        )


def _validate_assistant(source: Mapping[str, str], configured_role: str) -> None:
    from core.application.agent.settings import AgentSettings

    settings = AgentSettings.from_env(source)
    key = settings.api_key_env
    if settings.enabled and configured_role == "web" and not (source.get(key) or "").strip():
        raise ValueError(f"AGENT_ENABLED=true requires {key} on the web service.")


def _https_url(value: str) -> bool:
    try:
        parsed = urlsplit(value)
        return parsed.scheme == "https" and bool(parsed.hostname)
    except ValueError:
        return False


def _validate_bitrix_bot(source: Mapping[str, str]) -> None:
    """A running bot answers with the assistant and links back into the web app."""

    from core.application.agent.settings import AgentSettings
    from core.application.bitrix_bot.settings import BitrixBotSettings

    bot = BitrixBotSettings.from_env(source)
    if not bot.configured:
        raise ValueError(
            "The bitrix-bot service requires BITRIX_BOT_WEBHOOK_URL, BITRIX_BOT_TOKEN and "
            "BITRIX_BOT_ID."
        )
    if not _https_url(bot.webhook_url):
        raise ValueError("BITRIX_BOT_WEBHOOK_URL must be an HTTPS URL.")
    if not _https_url(bot.public_origin):
        raise ValueError(
            "WEB_PUBLIC_ORIGIN must be the HTTPS address of the web service; the bot's links "
            "point there."
        )
    if not bot.enabled:
        # BITRIX_BOT_ENABLED=false is the off switch: the process waits without polling.
        return
    assistant = AgentSettings.from_env(source)
    if not assistant.enabled:
        raise ValueError("BITRIX_BOT_ENABLED=true requires AGENT_ENABLED=true.")
    if not (source.get(assistant.api_key_env) or "").strip():
        raise ValueError(
            f"BITRIX_BOT_ENABLED=true requires {assistant.api_key_env} on the bitrix-bot service."
        )


def main() -> int:
    try:
        validate_production_environment()
    except ValueError as exc:
        print(str(exc))
        return 1
    print(
        "Startup configuration valid; dependency access and operational acceptance are separate checks."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
