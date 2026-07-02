"""Helpers for external CRM premium cache and mismatch detection."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from core.premium_metadata import PROTECTED_PREMIUM_SOURCES

INTEGRATION_BITRIX_PREMIUM = "bitrix_premium"


def _normalize_premium_display(value: str | None) -> str:
    text = str(value or "").strip()
    digits = re.sub(r"[^\d.]", "", text.replace(",", ""))
    if not digits:
        return ""
    try:
        return format(Decimal(digits).normalize(), "f")
    except (InvalidOperation, ValueError):
        return digits


def premium_values_differ(local: str | None, external: str | None) -> bool:
    local_norm = _normalize_premium_display(local)
    external_norm = _normalize_premium_display(external)
    if not local_norm and not external_norm:
        return False
    return local_norm != external_norm


def is_premium_mismatch(policy) -> bool:
    """True when CRM cache differs from display premium and local source is protected."""
    source = str(getattr(policy, "premium_source", "") or "")
    if source not in PROTECTED_PREMIUM_SOURCES:
        return False
    local_premium = getattr(policy, "premium", None)
    bitrix_premium = getattr(policy, "bitrix_premium", None)
    if not bitrix_premium:
        return False
    return premium_values_differ(local_premium, bitrix_premium)
