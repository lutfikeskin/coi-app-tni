"""Canonical policy number normalization helpers."""

from __future__ import annotations

import re
from typing import Any


def normalize_policy_number_for_matching(value: Any) -> str | None:
    """Strip spaces/hyphens for duplicate and Bitrix matching; None if empty."""
    if value is None:
        return None
    normalized = re.sub(r"[\s\-]+", "", str(value).strip().upper())
    return normalized or None


def normalize_policy_number_for_master_key(value: str | None) -> str:
    """Strip all non-alphanumeric characters for policy master/term keys."""
    return re.sub(r"[^A-Z0-9]", "", (value or "").upper())
