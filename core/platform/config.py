"""Runtime settings shared by Streamlit and future backend entry points."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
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


def _truthy(value: str | None) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def resolve_document_core_mode(source: Mapping[str, str]) -> str:
    mode = (source.get("DOCUMENT_CORE_MODE") or "disabled").strip().lower()
    if mode not in {"disabled", "shadow"}:
        raise ValueError("DOCUMENT_CORE_MODE must be disabled or shadow")
    return mode


def resolve_candidate_generation_mode(source: Mapping[str, str]) -> str:
    mode = (source.get("CANDIDATE_GENERATION_MODE") or "disabled").strip().lower()
    if mode not in {"disabled", "shadow"}:
        raise ValueError("CANDIDATE_GENERATION_MODE must be disabled or shadow")
    return mode


def resolve_shadow_field_comparison_mode(source: Mapping[str, str]) -> str:
    mode = (source.get("SHADOW_FIELD_COMPARISON_MODE") or "disabled").strip().lower()
    if mode not in {"disabled", "shadow"}:
        raise ValueError("SHADOW_FIELD_COMPARISON_MODE must be disabled or shadow")
    return mode


def resolve_document_core_persistence_mode(source: Mapping[str, str]) -> str:
    mode = (source.get("DOCUMENT_CORE_PERSISTENCE_MODE") or "disabled").strip().lower()
    if mode not in {"disabled", "shadow"}:
        raise ValueError("DOCUMENT_CORE_PERSISTENCE_MODE must be disabled or shadow")
    return mode


def resolve_candidate_persistence_mode(source: Mapping[str, str]) -> str:
    mode = (source.get("CANDIDATE_PERSISTENCE_MODE") or "disabled").strip().lower()
    if mode not in {"disabled", "shadow"}:
        raise ValueError("CANDIDATE_PERSISTENCE_MODE must be disabled or shadow")
    return mode


def resolve_extraction_plan_mode(source: Mapping[str, str]) -> str:
    mode = (source.get("EXTRACTION_PLAN_MODE") or "disabled").strip().lower()
    if mode not in {"disabled", "shadow"}:
        raise ValueError("EXTRACTION_PLAN_MODE must be disabled or shadow")
    return mode


@dataclass(frozen=True)
class RuntimeSettings:
    """Framework-neutral runtime settings for application services."""

    gemini_api_key: str = ""
    gmail_token_encryption_key: str = ""
    bitrix_webhook_url: str = ""
    bitrix_auto_sync: bool = False
    bitrix_sync_interval_hours: int = 6
    admin_emails: tuple[str, ...] = field(default_factory=tuple)
    auto_approved_domains: tuple[str, ...] = field(default_factory=tuple)
    audit_retention_days: int = DEFAULT_AUDIT_RETENTION_DAYS
    event_retention_days: int = DEFAULT_EVENT_RETENTION_DAYS
    coi_holders_path: Path | None = None
    document_core_mode: str = "disabled"
    candidate_generation_mode: str = "disabled"
    shadow_field_comparison_mode: str = "disabled"
    document_core_persistence_mode: str = "disabled"
    candidate_persistence_mode: str = "disabled"
    extraction_plan_mode: str = "disabled"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "RuntimeSettings":
        source = env if env is not None else os.environ
        return cls(
            gemini_api_key=(source.get("GEMINI_API_KEY") or "").strip(),
            gmail_token_encryption_key=(
                source.get("GMAIL_TOKEN_ENCRYPTION_KEY") or ""
            ).strip(),
            bitrix_webhook_url=(source.get("BITRIX_WEBHOOK_URL") or "").strip(),
            bitrix_auto_sync=_truthy(source.get("BITRIX_AUTO_SYNC")),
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
            document_core_mode=resolve_document_core_mode(source),
            candidate_generation_mode=resolve_candidate_generation_mode(source),
            shadow_field_comparison_mode=resolve_shadow_field_comparison_mode(source),
            document_core_persistence_mode=resolve_document_core_persistence_mode(source),
            candidate_persistence_mode=resolve_candidate_persistence_mode(source),
            extraction_plan_mode=resolve_extraction_plan_mode(source),
        )


def _positive_int(value: str | None, default: int) -> int:
    try:
        parsed = int(value or "")
    except (TypeError, ValueError):
        return default
    return parsed if parsed > 0 else default
