"""Bitrix webhook configuration helpers."""

from __future__ import annotations

from core.platform.config import RuntimeSettings
from integrations.bitrix.client import portal_base_url


def resolve_bitrix_webhook_url(
    settings: RuntimeSettings,
    session_override: str | None = None,
) -> str:
    """Return configured Bitrix webhook URL; settings beat session override."""
    configured = (settings.bitrix_webhook_url or "").strip()
    if configured:
        return configured
    return (session_override or "").strip()


def bitrix_portal_url(settings: RuntimeSettings) -> str:
    """Portal origin for deal links. Never exposes the webhook path or token."""
    return portal_base_url(settings.bitrix_webhook_url or "")
