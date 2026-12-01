"""Canonical policy number normalization helpers."""

from __future__ import annotations

import re
from typing import Any


def normalize_policy_number_for_master_key(value: str | None) -> str:
    """Strip all non-alphanumeric characters for policy master/term keys."""
    return re.sub(r"[^A-Z0-9]", "", (value or "").upper())


def normalize_policy_number_for_matching(value: Any) -> str | None:
    """Normalize for duplicate, Bitrix, and lifecycle matching (alphanumeric only)."""
    if value is None:
        return None
    cleaned = str(value).strip()
    if not cleaned:
        return None
    normalized = normalize_policy_number_for_master_key(cleaned)
    return normalized or None
