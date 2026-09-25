"""Premium provenance helpers shared by extraction, manual edit, and Bitrix sync."""

from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal, InvalidOperation

PREMIUM_SOURCE_EXTRACTION = "extraction"
PREMIUM_SOURCE_MANUAL = "manual"
PREMIUM_SOURCE_BITRIX = "bitrix"
PREMIUM_SOURCE_LEGACY = "legacy"

PROTECTED_PREMIUM_SOURCES = frozenset(
    {PREMIUM_SOURCE_EXTRACTION, PREMIUM_SOURCE_MANUAL, PREMIUM_SOURCE_LEGACY}
)


def parse_premium_parts(value: str | None) -> tuple[str, str]:
    """Parse a display premium string into amount and currency parts."""
    text = str(value or "").strip()
    if not text:
        return "", "USD"
    if "|" in text:
        amount_text, _, currency = text.partition("|")
        amount_text = amount_text.replace("$", "").replace(",", "").strip()
        currency = (currency or "USD").strip().upper() or "USD"
        try:
            amount = Decimal(amount_text)
        except (InvalidOperation, ValueError):
            return "", "USD"
        return str(amount), currency
    cleaned = re.sub(r"[^\d.]", "", text.replace(",", ""))
    if not cleaned:
        return "", "USD"
    try:
        amount = Decimal(cleaned)
    except (InvalidOperation, ValueError):
        return cleaned, "USD"
    return str(amount), "USD"


def apply_extraction_premium_metadata(policy_data: dict) -> None:
    """Set structured premium metadata when extraction includes a premium value."""
    premium = str(policy_data.get("premium") or "").strip()
    if not premium:
        return
    if not policy_data.get("premium_source"):
        policy_data["premium_source"] = PREMIUM_SOURCE_EXTRACTION
    if not policy_data.get("premium_amount"):
        amount, currency = parse_premium_parts(premium)
        policy_data["premium_amount"] = amount
        policy_data["premium_currency"] = currency


def should_apply_bitrix_premium(policy) -> bool:
    """Return True when Bitrix may overwrite the policy premium field."""
    if not str(getattr(policy, "premium", "") or "").strip():
        return True
    return str(getattr(policy, "premium_source", "") or "") == PREMIUM_SOURCE_BITRIX


def utcnow() -> datetime:
    return datetime.utcnow()
