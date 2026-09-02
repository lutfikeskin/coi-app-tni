"""Private canonical policy normalization helpers."""

from __future__ import annotations

import json
import math
import re
from dataclasses import fields
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from types import MappingProxyType
from typing import Any, Mapping, Sequence

from core.collection_compare import normalize_nullish_value
from core.coverage_normalization import coerce_limit_int
from core.premium_metadata import parse_premium_parts
from utils.naic_utils import resolve_naic_number
from utils.policy_number_utils import normalize_policy_number_for_matching
from utils.vehicle_utils import normalize_vin

_PRODUCT_EXTENSION_KEY = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)+$")
_TRUE_TEXTS = frozenset({"true", "1", "yes"})
_FALSE_TEXTS = frozenset({"false", "0", "no"})


class CanonicalPolicyError(ValueError):
    """Invalid canonical policy contract input."""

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
                raise CanonicalPolicyError(
                    "canonical mapping keys must be strings"
                )
            normalized_key = key.strip()
            if not normalized_key:
                raise CanonicalPolicyError(
                    "canonical mapping keys must be non-empty strings"
                )
            if normalized_key in encoded:
                raise CanonicalPolicyError(
                    "canonical mapping keys collide after normalization"
                )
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


def _decimal_text(value: Any) -> str | None:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    if not amount.is_finite():
        return None
    return format(amount.normalize(), "f")


def _normalize_text(value: Any) -> str | None:
    value = normalize_nullish_value(value)
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _normalize_date(value: Any) -> str | None:
    value = normalize_nullish_value(value)
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return text


def _normalize_bool(value: Any) -> bool | None:
    value = normalize_nullish_value(value)
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            return None
        return bool(value)
    text = str(value).strip().lower()
    if text in _TRUE_TEXTS:
        return True
    if text in _FALSE_TEXTS:
        return False
    return None


def _normalize_int(value: Any) -> int | None:
    return coerce_limit_int(normalize_nullish_value(value))


def _normalize_policy_number(value: Any) -> str | None:
    return normalize_policy_number_for_matching(value)


def _normalize_vin(value: Any) -> str | None:
    value = normalize_nullish_value(value)
    if value is None:
        return None
    text = str(value).strip().upper()
    if not text:
        return None
    return normalize_vin(text) or text


def _normalize_premium(
    *,
    amount: Any = None,
    currency: Any = None,
    display: Any = None,
) -> tuple[str | None, str | None]:
    amount = normalize_nullish_value(amount)
    currency = normalize_nullish_value(currency)
    display = normalize_nullish_value(display)
    if amount is not None or currency is not None:
        amount_text = None
        if amount is not None:
            amount_text = _decimal_text(amount)
            if amount_text is None:
                amount_text = _normalize_text(amount)
        currency_text = _normalize_text(currency)
        if currency_text is not None:
            currency_text = currency_text.upper()
        return amount_text, currency_text
    if display is None:
        return None, None
    parsed_amount, parsed_currency = parse_premium_parts(str(display))
    if not parsed_amount:
        return None, None
    return _decimal_text(parsed_amount) or parsed_amount, (parsed_currency or None)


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


def _mapping(value: Any, *, name: str) -> Mapping[str, Any]:
    if value is None:
        return {}
    if isinstance(value, Mapping):
        return value
    raise CanonicalPolicyError(f"{name} must be a mapping")


def _records(value: Any, *, name: str) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (str, bytes, Mapping)):
        raise CanonicalPolicyError(f"{name} must be a collection of records")
    try:
        return list(value)
    except TypeError as exc:
        raise CanonicalPolicyError(f"{name} must be a collection of records") from exc


def _attr(obj: Any, *names: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, Mapping):
        for name in names:
            if name in obj:
                return obj[name]
        return default
    for name in names:
        if hasattr(obj, name):
            return getattr(obj, name)
    return default


def _first_present(*values: Any) -> Any:
    for value in values:
        if normalize_nullish_value(value) is not None:
            return value
    return None


def _freeze_extension_value(value: Any, *, name: str) -> Any:
    """Deep-copy and freeze a JSON-safe extension value."""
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
        frozen: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise CanonicalPolicyError(
                    f"{name} nested mapping keys must be strings"
                )
            normalized_key = key.strip()
            if not normalized_key:
                raise CanonicalPolicyError(
                    f"{name} nested mapping keys must be non-empty strings"
                )
            if normalized_key in frozen:
                raise CanonicalPolicyError(
                    f"{name} has colliding nested mapping keys after normalization"
                )
            frozen[normalized_key] = _freeze_extension_value(item, name=name)
        return MappingProxyType(frozen)
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_extension_value(item, name=name) for item in value)
    raise CanonicalPolicyError(
        f"unsupported type for canonical serialization: {type(value).__name__}"
    )


def _normalize_product_extensions(value: Any) -> Mapping[str, Any]:
    if value is None:
        return MappingProxyType({})
    mapping = _mapping(value, name="product_extensions")
    normalized: dict[str, Any] = {}
    for key, item in mapping.items():
        if not isinstance(key, str) or not _PRODUCT_EXTENSION_KEY.fullmatch(key.strip()):
            raise CanonicalPolicyError(
                "product extension keys must be explicitly namespaced "
                "(example: commercial_auto.fleet_rating)"
            )
        normalized_key = key.strip()
        if normalized_key in normalized:
            raise CanonicalPolicyError(
                "product extension keys collide after normalization"
            )
        normalized[normalized_key] = _freeze_extension_value(
            item, name="product_extensions"
        )
    return MappingProxyType(normalized)

