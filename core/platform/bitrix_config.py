"""Bitrix webhook configuration helpers."""

from __future__ import annotations

from core.platform.config import RuntimeSettings


def resolve_bitrix_webhook_url(
    settings: RuntimeSettings,
    session_override: str | None = None,
) -> str:
    """Return configured Bitrix webhook URL; settings beat session override."""
    configured = (settings.bitrix_webhook_url or "").strip()
    if configured:
        return configured
    return (session_override or "").strip()
