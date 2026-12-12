"""Premium display-string parsing."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation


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
