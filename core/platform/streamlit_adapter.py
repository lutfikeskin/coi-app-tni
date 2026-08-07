"""Streamlit-specific adapters for framework-neutral runtime settings."""

from __future__ import annotations

import os
from typing import Any

from core.platform.config import (
    RuntimeSettings,
    _bounded_int,
    _truthy,
    parse_csv,
    resolve_candidate_generation_mode,
    resolve_candidate_persistence_mode,
    resolve_document_core_mode,
    resolve_document_core_persistence_mode,
    resolve_extraction_plan_mode,
    resolve_shadow_field_comparison_mode,
)


def _streamlit_secret(st_module: Any, name: str, default: str = "") -> str:
    try:
        return str(st_module.secrets.get(name, default) or "")
    except Exception:
        return default


def runtime_settings_from_streamlit(st_module: Any) -> RuntimeSettings:
    """Build runtime settings from Streamlit secrets/session state plus env fallback."""
    env_settings = RuntimeSettings.from_env()
    gemini_key = (
        str(st_module.session_state.get("GEMINI_API_KEY", "") or "").strip()
        or _streamlit_secret(st_module, "GEMINI_API_KEY", "").strip()
        or env_settings.gemini_api_key
    )
    gmail_token_key = (
        _streamlit_secret(st_module, "GMAIL_TOKEN_ENCRYPTION_KEY", "").strip()
        or env_settings.gmail_token_encryption_key
    )
    bitrix_webhook_url = (
        _streamlit_secret(st_module, "BITRIX_WEBHOOK_URL", "").strip()
        or env_settings.bitrix_webhook_url
    )
    bitrix_auto_sync = _truthy(
        _streamlit_secret(st_module, "BITRIX_AUTO_SYNC", os.getenv("BITRIX_AUTO_SYNC", ""))
    ) or env_settings.bitrix_auto_sync
    bitrix_sync_interval_hours = _bounded_int(
        _streamlit_secret(
            st_module,
            "BITRIX_SYNC_INTERVAL_HOURS",
            os.getenv("BITRIX_SYNC_INTERVAL_HOURS", ""),
        ),
        env_settings.bitrix_sync_interval_hours,
        minimum=1,
        maximum=168,
    )
    admin_emails = parse_csv(
        _streamlit_secret(st_module, "ADMIN_EMAILS", os.getenv("ADMIN_EMAILS", ""))
    )
    auto_approved_domains = parse_csv(
        _streamlit_secret(
            st_module,
            "AUTO_APPROVED_DOMAINS",
            os.getenv("AUTO_APPROVED_DOMAINS", ""),
        )
    )
    # These runtime controls intentionally do not read browser session state.
    # Only approved Streamlit secrets or process environment can enable shadowing.
    document_core_mode = resolve_document_core_mode(
        {
            "DOCUMENT_CORE_MODE": _streamlit_secret(
                st_module,
                "DOCUMENT_CORE_MODE",
                os.getenv("DOCUMENT_CORE_MODE", ""),
            )
        }
    )
    candidate_generation_mode = resolve_candidate_generation_mode(
        {
            "CANDIDATE_GENERATION_MODE": _streamlit_secret(
                st_module,
                "CANDIDATE_GENERATION_MODE",
                os.getenv("CANDIDATE_GENERATION_MODE", ""),
            )
        }
    )
    shadow_field_comparison_mode = resolve_shadow_field_comparison_mode(
        {
            "SHADOW_FIELD_COMPARISON_MODE": _streamlit_secret(
                st_module,
                "SHADOW_FIELD_COMPARISON_MODE",
                os.getenv("SHADOW_FIELD_COMPARISON_MODE", ""),
            )
        }
    )
    document_core_persistence_mode = resolve_document_core_persistence_mode(
        {
            "DOCUMENT_CORE_PERSISTENCE_MODE": _streamlit_secret(
                st_module,
                "DOCUMENT_CORE_PERSISTENCE_MODE",
                os.getenv("DOCUMENT_CORE_PERSISTENCE_MODE", ""),
            )
        }
    )
    candidate_persistence_mode = resolve_candidate_persistence_mode(
        {
            "CANDIDATE_PERSISTENCE_MODE": _streamlit_secret(
                st_module,
                "CANDIDATE_PERSISTENCE_MODE",
                os.getenv("CANDIDATE_PERSISTENCE_MODE", ""),
            )
        }
    )
    extraction_plan_mode = resolve_extraction_plan_mode(
        {
            "EXTRACTION_PLAN_MODE": _streamlit_secret(
                st_module,
                "EXTRACTION_PLAN_MODE",
                os.getenv("EXTRACTION_PLAN_MODE", ""),
            )
        }
    )
    return RuntimeSettings(
        gemini_api_key=gemini_key,
        gmail_token_encryption_key=gmail_token_key,
        bitrix_webhook_url=bitrix_webhook_url,
        bitrix_auto_sync=bitrix_auto_sync,
        bitrix_sync_interval_hours=bitrix_sync_interval_hours,
        admin_emails=admin_emails or env_settings.admin_emails,
        auto_approved_domains=auto_approved_domains
        or env_settings.auto_approved_domains,
        audit_retention_days=env_settings.audit_retention_days,
        event_retention_days=env_settings.event_retention_days,
        document_core_mode=document_core_mode,
        candidate_generation_mode=candidate_generation_mode,
        shadow_field_comparison_mode=shadow_field_comparison_mode,
        document_core_persistence_mode=document_core_persistence_mode,
        candidate_persistence_mode=candidate_persistence_mode,
        extraction_plan_mode=extraction_plan_mode,
    )
