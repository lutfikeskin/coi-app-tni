"""Missing-value checks shared by canonical content and collection comparison."""

from __future__ import annotations

import math
from typing import Any

_TEXTUAL_NULLS = frozenset({"", "<na>", "n/a", "na", "nan", "none", "null"})


def is_nullish(value: Any) -> bool:
    """Return True for UI/database missing-value representations without pandas."""
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip().casefold() in _TEXTUAL_NULLS
    if isinstance(value, float):
        return math.isnan(value)
    try:
        comparison = value != value  # noqa: PLR0124 - NaN check for non-float scalars
    except Exception:  # pragma: no cover - defensive for third-party scalar types
        return False
    try:
        return bool(comparison)
    except (TypeError, ValueError):
        return False


def normalize_nullish_value(value: Any) -> Any | None:
    """Convert null-like editor values to None while preserving real scalar values."""
    return None if is_nullish(value) else value
