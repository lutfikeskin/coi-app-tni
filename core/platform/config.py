"""Runtime settings for FastAPI, workers, and other backend entry points."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from core.audit import DEFAULT_AUDIT_RETENTION_DAYS
from core.telemetry import DEFAULT_EVENT_RETENTION_DAYS


def parse_csv(value: str | None) -> tuple[str, ...]:
    """Parse comma-separated config values into normalized non-empty strings."""
    if not value:
        return ()
    return tuple(item.strip() for item in value.split(",") if item.strip())


def resolve_event_retention_days(source: Mapping[str, str]) -> int:
    """Prefer EVENT_RETENTION_DAYS, then APP_EVENT_RETENTION_DAYS, then module default."""
    if source.get("EVENT_RETENTION_DAYS"):
        return _positive_int(source.get("EVENT_RETENTION_DAYS"), DEFAULT_EVENT_RETENTION_DAYS)
    if source.get("APP_EVENT_RETENTION_DAYS"):
        return _positive_int(source.get("APP_EVENT_RETENTION_DAYS"), DEFAULT_EVENT_RETENTION_DAYS)
    return DEFAULT_EVENT_RETENTION_DAYS


DEFAULT_GEMINI_REQUEST_TIMEOUT_SECONDS = 120
# Queued or running PDF extraction jobs one user may have at once.
DEFAULT_MAX_OUTSTANDING_JOBS_PER_USER = 25


def gemini_request_timeout_seconds(env: Mapping[str, str] | None = None) -> int:
    """Per-request Gemini deadline; must stay below the worker soft time limit."""
    source = env if env is not None else os.environ
    return _bounded_int(
        source.get("GEMINI_REQUEST_TIMEOUT_SECONDS"),
        DEFAULT_GEMINI_REQUEST_TIMEOUT_SECONDS,
        minimum=1,
        maximum=600,
    )


def extraction_decision_routing_enabled(env: Mapping[str, str] | None = None) -> bool:
    """Classify uploads with the Decisions API before asking the routing model."""
    return _flag(env, "EXTRACTION_DECISION_ROUTING")


def extraction_inline_pdf_enabled(env: Mapping[str, str] | None = None) -> bool:
    """Send PDFs inside Gemini requests instead of through the Files API (on by default)."""
    return _flag(env, "EXTRACTION_INLINE_PDF", default=True)


def _flag(env: Mapping[str, str] | None, name: str, *, default: bool = False) -> bool:
    source = env if env is not None else os.environ
    raw = (source.get(name) or "").strip().lower()
    if not raw:
        return default
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    return default


def _bounded_int(value: str | None, default: int, *, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value or "")
    except (TypeError, ValueError):
        parsed = default
    if parsed < minimum:
        return minimum
    if parsed > maximum:
        return maximum
    return parsed


@dataclass(frozen=True)
class RuntimeSettings:
    """Framework-neutral runtime settings for application services."""

    gemini_api_key: str = ""
    anthropic_api_key: str = ""
    openai_api_key: str = field(default="", repr=False)
    gemini_request_timeout_seconds: int = DEFAULT_GEMINI_REQUEST_TIMEOUT_SECONDS
    extraction_max_outstanding_jobs_per_user: int = DEFAULT_MAX_OUTSTANDING_JOBS_PER_USER
    gmail_token_encryption_key: str = ""
    bitrix_webhook_url: str = ""
    bitrix_sync_interval_hours: int = 6
    admin_emails: tuple[str, ...] = field(default_factory=tuple)
    auto_approved_domains: tuple[str, ...] = field(default_factory=tuple)
    audit_retention_days: int = DEFAULT_AUDIT_RETENTION_DAYS
    event_retention_days: int = DEFAULT_EVENT_RETENTION_DAYS
    coi_holders_path: Path | None = None

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> RuntimeSettings:
        source = env if env is not None else os.environ
        return cls(
            gemini_api_key=(source.get("GEMINI_API_KEY") or "").strip(),
            anthropic_api_key=(source.get("ANTHROPIC_API_KEY") or "").strip(),
            openai_api_key=(source.get("OPENAI_API_KEY") or "").strip(),
            gemini_request_timeout_seconds=gemini_request_timeout_seconds(source),
            extraction_max_outstanding_jobs_per_user=_bounded_int(
                source.get("EXTRACTION_MAX_OUTSTANDING_JOBS_PER_USER"),
                DEFAULT_MAX_OUTSTANDING_JOBS_PER_USER,
                minimum=1,
                maximum=10_000,
            ),
            gmail_token_encryption_key=(source.get("GMAIL_TOKEN_ENCRYPTION_KEY") or "").strip(),
            bitrix_webhook_url=(source.get("BITRIX_WEBHOOK_URL") or "").strip(),
            bitrix_sync_interval_hours=_bounded_int(
                source.get("BITRIX_SYNC_INTERVAL_HOURS"),
                6,
                minimum=1,
                maximum=168,
            ),
            admin_emails=parse_csv(source.get("ADMIN_EMAILS")),
            auto_approved_domains=parse_csv(source.get("AUTO_APPROVED_DOMAINS")),
            audit_retention_days=_positive_int(
                source.get("AUDIT_RETENTION_DAYS"),
                DEFAULT_AUDIT_RETENTION_DAYS,
            ),
            event_retention_days=resolve_event_retention_days(source),
            coi_holders_path=(
                Path(source["COI_HOLDERS_PATH"].strip())
                if source.get("COI_HOLDERS_PATH", "").strip()
                else None
            ),
        )


def _positive_int(value: str | None, default: int) -> int:
    try:
        parsed = int(value or "")
    except (TypeError, ValueError):
        return default
    return parsed if parsed > 0 else default
