"""Canonical comparison for reviewed extraction corrections."""

from __future__ import annotations

import copy
import json
import re
from datetime import date, datetime
from typing import Any

from core.extraction_canonical import canonicalize_extraction_payload
from core.extraction_compare import LIMIT_FIELDS, normalize_policy_field
from policyextract.ontology.limits import FLAT_LIMIT_POLICY_KEYS
from policyextract.ontology.normalization import coerce_limit_int

_DATE_FIELDS = frozenset({"effective_date", "expiration_date"})


def _canonical_date(value: Any) -> str:
    if isinstance(value, (date, datetime)):
        return value.date().isoformat() if isinstance(value, datetime) else value.isoformat()
    text = str(value or "").strip()
    for pattern in ("%Y-%m-%d", "%m/%d/%Y"):
        try:
            return datetime.strptime(text, pattern).date().isoformat()
        except ValueError:
            continue
    return text.casefold()


def canonical_field_value(field_name: str, value: Any) -> Any:
    """Return a comparison form; callers continue to retain the original values."""
    if value is None:
        return None
    if field_name in _DATE_FIELDS:
        return _canonical_date(value)
    if field_name in FLAT_LIMIT_POLICY_KEYS:
        return normalize_policy_field(field_name, value)
    if isinstance(value, str):
        return re.sub(r"\s+", " ", value).strip().casefold()
    return value


def canonical_coverage_value(rows: Any) -> list[dict]:
    """Normalize integer coverage limits and order-insensitively compare rows."""
    normalized_rows = copy.deepcopy(rows if isinstance(rows, list) else [])
    for row in normalized_rows:
        if not isinstance(row, dict):
            continue
        limits = row.get("limits")
        if isinstance(limits, dict):
            for field in LIMIT_FIELDS:
                if field in limits:
                    coerced = coerce_limit_int(limits[field])
                    if coerced is not None:
                        limits[field] = coerced
        if "deductible" in row:
            coerced = coerce_limit_int(row.get("deductible"))
            if coerced is not None:
                row["deductible"] = coerced
    canonical = (
        canonicalize_extraction_payload(
            {"policy": {}, "coverages": normalized_rows, "vehicles": []}
        ).get("coverages")
        or []
    )
    return sorted(
        canonical,
        key=lambda row: json.dumps(row, sort_keys=True, default=str),
    )


def is_human_correction(field_name: str, original: Any, reviewed: Any) -> bool:
    """True only if the reviewed value differs after domain canonicalization."""
    if field_name == "coverages":
        return canonical_coverage_value(original) != canonical_coverage_value(reviewed)
    return canonical_field_value(field_name, original) != canonical_field_value(
        field_name, reviewed
    )
