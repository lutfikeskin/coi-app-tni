"""Private canonical policy serialization and tenant helpers.

The content normalization helpers and CanonicalPolicyError live in
policyextract.model._support and are re-exported here for compatibility.
Remove in Milestone 9 of the extraction library ExecPlan.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import fields
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from policyextract._util.nullish import normalize_nullish_value
from policyextract.model._support import (
    CanonicalPolicyError,
    _attr,
    _decimal_text,
    _mapping,
    _normalize_date,
    _normalize_policy_number,
    _normalize_product_extensions,
    _normalize_text,
    _records,
)

__all__ = [
    "CanonicalPolicyError",
    "_attr",
    "_canonical_value",
    "_dataclass_dict",
    "_decimal_text",
    "_json_text",
    "_mapping",
    "_normalize_date",
    "_normalize_policy_number",
    "_normalize_product_extensions",
    "_normalize_sha256",
    "_normalize_text",
    "_optional_id",
    "_records",
    "_require_tenant_id",
    "_require_usable_policy_number",
    "_sorted_collection",
    "parse_canonical_json",
]


def _reject_constant(name: str) -> None:
    raise CanonicalPolicyError(f"non-JSON-safe constant in canonical JSON: {name}")


def parse_canonical_json(text: str) -> Any:
    """Parse JSON, rejecting NaN/Infinity and invalid documents."""
    if not isinstance(text, str):
        raise CanonicalPolicyError("canonical JSON must be a string")
    try:
        return json.loads(text, parse_constant=_reject_constant)
    except json.JSONDecodeError as exc:
        raise CanonicalPolicyError(f"invalid canonical JSON: {exc.msg}") from exc


def _json_text(value: Any) -> str:
    try:
        return json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise CanonicalPolicyError(f"value is not JSON-safe: {exc}") from exc


def _canonical_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise CanonicalPolicyError("non-finite float is not JSON-safe")
        return value
    if isinstance(value, Decimal):
        text = _decimal_text(value)
        if text is None:
            raise CanonicalPolicyError("non-finite decimal is not JSON-safe")
        return text
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Mapping):
        encoded: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise CanonicalPolicyError("canonical mapping keys must be strings")
            normalized_key = key.strip()
            if not normalized_key:
                raise CanonicalPolicyError("canonical mapping keys must be non-empty strings")
            if normalized_key in encoded:
                raise CanonicalPolicyError("canonical mapping keys collide after normalization")
            encoded[normalized_key] = _canonical_value(item)
        return encoded
    if isinstance(value, (list, tuple)):
        return [_canonical_value(item) for item in value]
    raise CanonicalPolicyError(
        f"unsupported type for canonical serialization: {type(value).__name__}"
    )


def _sorted_collection(items: Sequence[Any]) -> list[Any]:
    encoded = [_canonical_value(item) for item in items]
    return sorted(encoded, key=_json_text)


def _dataclass_dict(obj: Any) -> dict[str, Any]:
    return {item.name: getattr(obj, item.name) for item in fields(obj)}


def _require_tenant_id(tenant_id: Any) -> int:
    if isinstance(tenant_id, bool) or not isinstance(tenant_id, int) or tenant_id <= 0:
        raise CanonicalPolicyError(
            "tenant_id must be a positive integer supplied by a trusted caller; "
            "it is never inferred from Policy.id and never defaults to 1"
        )
    return tenant_id


def _require_usable_policy_number(value: Any) -> str:
    normalized = _normalize_policy_number(value)
    if not normalized:
        raise CanonicalPolicyError("snapshot requires a usable policy number")
    return normalized


def _optional_id(value: Any, *, name: str) -> int | None:
    value = normalize_nullish_value(value)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise CanonicalPolicyError(f"{name} must be a positive integer when present")
    return value


def _normalize_sha256(value: Any) -> str | None:
    text = _normalize_text(value)
    if text is None:
        return None
    digest = text.lower()
    if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
        raise CanonicalPolicyError(
            "source_document_sha256 must be a 64-character hex SHA-256 digest"
        )
    return digest
