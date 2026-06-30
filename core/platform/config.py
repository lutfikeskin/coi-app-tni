"""Runtime settings shared by Streamlit and future backend entry points."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Mapping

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


@dataclass(frozen=True)
class RuntimeSettings:
    """Framework-neutral runtime settings for application services."""

    gemini_api_key: str = ""
    gmail_token_encryption_key: str = ""
    bitrix_webhook_url: str = ""
    admin_emails: tuple[str, ...] = field(default_factory=tuple)
    auto_approved_domains: tuple[str, ...] = field(default_factory=tuple)
    audit_retention_days: int = DEFAULT_AUDIT_RETENTION_DAYS
    event_retention_days: int = DEFAULT_EVENT_RETENTION_DAYS

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "RuntimeSettings":
        source = env if env is not None else os.environ
        return cls(
            gemini_api_key=(source.get("GEMINI_API_KEY") or "").strip(),
            gmail_token_encryption_key=(
                source.get("GMAIL_TOKEN_ENCRYPTION_KEY") or ""
            ).strip(),
            bitrix_webhook_url=(source.get("BITRIX_WEBHOOK_URL") or "").strip(),
            admin_emails=parse_csv(source.get("ADMIN_EMAILS")),
            auto_approved_domains=parse_csv(source.get("AUTO_APPROVED_DOMAINS")),
            audit_retention_days=_positive_int(
                source.get("AUDIT_RETENTION_DAYS"),
                DEFAULT_AUDIT_RETENTION_DAYS,
            ),
            event_retention_days=resolve_event_retention_days(source),
        )


def _positive_int(value: str | None, default: int) -> int:
    try:
        parsed = int(value or "")
    except (TypeError, ValueError):
        return default
    return parsed if parsed > 0 else default
