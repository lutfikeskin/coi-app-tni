"""Phone and email normalization for party contact points. No database access."""

from __future__ import annotations

import re
from dataclasses import dataclass

PHONE = "phone"
EMAIL = "email"
MIN_PHONE_DIGITS = 7
MAX_VALUE_CHARS = 320
_EXTENSION_RE = re.compile(r"(?:\bext\.?|\bx|#)\s*\d*\s*$", re.IGNORECASE)


def normalize_email(value: str | None) -> str | None:
    """Lowercased address for comparison, or None when it is not a plausible email."""
    text = str(value or "").strip().lower()
    if not text or len(text) > MAX_VALUE_CHARS or any(ch.isspace() for ch in text):
        return None
    if text.count("@") != 1:
        return None
    local, domain = text.split("@")
    if not local or "." not in domain or domain.startswith(".") or domain.endswith("."):
        return None
    return text


def normalize_phone(value: str | None) -> str | None:
    """Comparison value for a phone number, or None when it has too few digits.

    North American numbers written with 10 digits, or 11 starting with 1,
    become ``+1`` and ten digits; input that began with ``+`` keeps ``+`` and
    its digits; anything else keeps digits only. A trailing extension is not
    part of the comparison value.
    """
    text = str(value or "").strip()
    if not text or len(text) > MAX_VALUE_CHARS:
        return None
    text = _EXTENSION_RE.sub("", text).strip()
    digits = "".join(ch for ch in text if ch.isdigit())
    if len(digits) < MIN_PHONE_DIGITS:
        return None
    if text.startswith("+"):
        return f"+{digits}"
    if len(digits) == 10:
        return f"+1{digits}"
    if len(digits) == 11 and digits.startswith("1"):
        return f"+{digits}"
    return digits


@dataclass(frozen=True)
class ContactPointInput:
    kind: str  # "phone" or "email"
    value: str
    normalized_value: str
    label: str | None


def contact_point_inputs(
    phones: list[tuple[str, str | None]] | tuple[tuple[str, str | None], ...],
    emails: list[tuple[str, str | None]] | tuple[tuple[str, str | None], ...],
    *,
    limit_per_kind: int = 5,
) -> list[ContactPointInput]:
    """Valid, de-duplicated inputs in source order, at most ``limit_per_kind`` per kind."""
    result: list[ContactPointInput] = []
    for kind, entries, normalize in (
        (PHONE, phones, normalize_phone),
        (EMAIL, emails, normalize_email),
    ):
        seen: set[str] = set()
        for raw_value, raw_label in entries:
            value = str(raw_value or "").strip()[:MAX_VALUE_CHARS]
            normalized = normalize(value)
            if normalized is None or normalized in seen:
                continue
            seen.add(normalized)
            label = str(raw_label or "").strip().lower()[:32] or None
            result.append(ContactPointInput(kind, value, normalized, label))
            if len(seen) >= limit_per_kind:
                break
    return result
