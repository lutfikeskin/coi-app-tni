"""Side-effect-free startup checks; errors identify settings, never their values."""

from __future__ import annotations

import os
from collections.abc import Mapping
from urllib.parse import urlsplit

from sqlalchemy.engine import make_url


def application_environment(env: Mapping[str, str]) -> str:
    value = (env.get("APP_ENV") or "development").strip().lower()
    if value not in {"development", "test", "production"}:
        raise ValueError("APP_ENV must be development, test, or production.")
    return value


def require_postgres_url(value: str) -> None:
    try:
        url = make_url(value)
        valid = url.get_backend_name() == "postgresql" and bool(url.host and url.database)
    except Exception:
        valid = False
    if not valid:
        raise ValueError("DATABASE_URL must be an explicit PostgreSQL URL in production.") from None


def require_redis_url(value: str) -> None:
    try:
        url = urlsplit(value)
        valid = url.scheme in {"redis", "rediss"} and bool(url.hostname)
        _ = url.port
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("REDIS_URL must be an explicit Redis URL in production.") from None


def validate_production_environment(
    env: Mapping[str, str] | None = None, *, role: str | None = None
) -> None:
    """Validate before opening clients. External permissions require an ops check."""
    source = os.environ if env is None else env
    if application_environment(source) != "production":
        return
    configured_role = (source.get("SERVICE_ROLE") or "").strip()
    if configured_role not in {"web", "worker", "scheduler"}:
        raise ValueError("SERVICE_ROLE must explicitly be web, worker, or scheduler in production.")
    if role is not None and configured_role != role:
        raise ValueError("SERVICE_ROLE does not match the process entry point.")
    require_postgres_url((source.get("DATABASE_URL") or "").strip())
    require_redis_url((source.get("REDIS_URL") or "").strip())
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
            valid = (
                parsed.scheme == "https"
                and bool(parsed.hostname)
                and not (parsed.username or parsed.password or parsed.query or parsed.fragment)
            )
            _ = parsed.port
        except ValueError:
            valid = False
        if not valid:
            raise ValueError(
                "WEB_S3_ENDPOINT_URL must be an HTTPS endpoint without credentials or query parameters."
            ) from None
    if configured_role == "web" and not (source.get("WEB_FORWARDED_ALLOW_IPS") or "").strip():
        raise ValueError(
            "WEB_FORWARDED_ALLOW_IPS must explicitly identify trusted proxies in production."
        )
    _validate_assistant(source, configured_role)


def _validate_assistant(source: Mapping[str, str], configured_role: str) -> None:
    from core.application.agent.settings import AgentSettings

    settings = AgentSettings.from_env(source)
    if (
        settings.enabled
        and configured_role == "web"
        and not (source.get("GEMINI_API_KEY") or "").strip()
    ):
        raise ValueError("AGENT_ENABLED=true requires GEMINI_API_KEY on the web service.")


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
