"""Shared canonical collection snapshots and signatures for policy comparison."""

from __future__ import annotations

import math
from typing import Any

from core.coverage_normalization import coerce_limit_int
from utils.text_utils import normalize_string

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


def _display_value(value: Any) -> Any | None:
    value = normalize_nullish_value(value)
    if isinstance(value, str):
        return value.strip() or None
    return value


def _sig_string(value: Any) -> str:
    value = normalize_nullish_value(value)
    normalized = normalize_string(value)
    return "" if normalized is None or is_nullish(normalized) else str(normalized)


def _first_present(*values: Any) -> Any | None:
    for value in values:
        value = normalize_nullish_value(value)
        if value is not None:
            return value
    return None


def _sig_limit(value: Any) -> str:
    """Canonical integer coverage amount; fall back to normalized descriptors."""
    value = normalize_nullish_value(value)
    amount = coerce_limit_int(value)
    return str(amount) if amount is not None else _sig_string(value)


def sig_bool(value: Any) -> str:
    """Canonical bool for collection multiset comparison: '' = not excluded."""
    if is_nullish(value):
        return ""
    if isinstance(value, bool):
        return "1" if value else ""
    if isinstance(value, (int, float)):
        return "1" if value else ""
    text = str(value).strip().lower()
    if text in {"false", "0", "no"}:
        return ""
    if text in {"true", "1", "yes"}:
        return "1"
    return ""


def vehicle_record_from_row(vehicle: Any) -> dict[str, Any]:
    """Stable vehicle dict for persisted and incoming collection previews."""
    if isinstance(vehicle, dict):
        getter = vehicle.get
    else:
        getter = lambda key, default=None: getattr(vehicle, key, default)
    return {
        "vin": _display_value(getter("vin")),
        "year": _display_value(getter("year")),
        "make": _display_value(getter("make")),
        "model": _display_value(getter("model")),
        "gvw": _display_value(getter("gvw")),
        "type": _display_value(_first_present(getter("type"), getter("vehicle_type"))),
        "chassis": _display_value(getter("chassis")),
        "body": _display_value(getter("body")),
    }


def vehicle_compare_sig(vehicle: Any) -> tuple[str, str, str, str, str, str, str, str]:
    """Normalized vehicle signature for multiset comparison."""
    record = vehicle_record_from_row(vehicle)
    return (
        _sig_string(record.get("vin")),
        _sig_string(record.get("year")),
        _sig_string(record.get("make")),
        _sig_string(record.get("model")),
        _sig_string(record.get("gvw")),
        _sig_string(record.get("type")),
        _sig_string(record.get("chassis")),
        _sig_string(record.get("body")),
    )


def driver_record_from_row(driver: Any) -> dict[str, Any]:
    """Stable driver dict for diff display."""
    if isinstance(driver, dict):
        getter = driver.get
    else:
        getter = lambda key, default=None: getattr(driver, key, default)
    return {
        "full_name": _display_value(getter("full_name")),
        "license_number": _display_value(getter("license_number")),
        "is_excluded": sig_bool(getter("is_excluded")) == "1",
    }


def normalize_driver_record(driver: dict) -> dict:
    """Coerce driver dict defaults before compare/save."""
    return {
        **driver,
        "full_name": _display_value(driver.get("full_name")),
        "license_number": _display_value(driver.get("license_number")),
        "is_excluded": sig_bool(driver.get("is_excluded")) == "1",
    }


def driver_compare_sig(driver: Any) -> tuple[str, str, str]:
    """Normalized driver signature for multiset comparison."""
    record = driver_record_from_row(driver)
    return (
        _sig_string(record.get("full_name")),
        _sig_string(record.get("license_number")),
        sig_bool(record.get("is_excluded")),
    )


def coverage_record_from_row(coverage: Any) -> dict[str, Any]:
    """Stable coverage dict with the associated vehicle VIN when present."""
    if isinstance(coverage, dict):
        getter = coverage.get
        limits = coverage.get("limits") if isinstance(coverage.get("limits"), dict) else {}
        vehicle_vin = getter("vehicle_vin")
    else:
        getter = lambda key, default=None: getattr(coverage, key, default)
        limits = {}
        vehicle = getattr(coverage, "vehicle", None)
        vehicle_vin = getattr(vehicle, "vin", None)
    return {
        "coverage_code": _display_value(getter("coverage_code")),
        "family": _display_value(getter("family")),
        "type": _display_value(_first_present(getter("type"), getter("display_name"))),
        "vehicle_vin": _display_value(vehicle_vin),
        "per_person": _display_value(
            _first_present(getter("per_person"), limits.get("per_person"))
        ),
        "per_accident": _display_value(
            _first_present(getter("per_accident"), limits.get("per_accident"))
        ),
        "per_occurrence": _display_value(
            _first_present(getter("per_occurrence"), limits.get("per_occurrence"))
        ),
        "combined_single_limit": _display_value(
            _first_present(getter("combined_single_limit"), limits.get("combined_single_limit"))
        ),
        "aggregate": _display_value(_first_present(getter("aggregate"), limits.get("aggregate"))),
        "deductible": _display_value(
            _first_present(getter("deductible"), limits.get("deductible"))
        ),
        "limit_descriptor": _display_value(getter("limit_descriptor")),
    }


def coverage_compare_sig(coverage: Any) -> tuple[str, ...]:
    """Canonical coverage signature shared by history and reviewer diff display."""
    record = coverage_record_from_row(coverage)
    return (
        _sig_string(record.get("coverage_code")),
        _sig_string(record.get("family")),
        _sig_string(record.get("type")),
        _sig_string(record.get("vehicle_vin")),
        _sig_limit(record.get("per_person")),
        _sig_limit(record.get("per_accident")),
        _sig_limit(record.get("per_occurrence")),
        _sig_limit(record.get("combined_single_limit")),
        _sig_limit(record.get("aggregate")),
        _sig_limit(record.get("deductible")),
        _sig_string(record.get("limit_descriptor")),
    )


def coverage_identity(coverage: Any) -> tuple[str, str] | None:
    """Return the safe auto coverage pairing identity, or None when incomplete."""
    record = coverage_record_from_row(coverage)
    code = _sig_string(record.get("coverage_code"))
    vin = _sig_string(record.get("vehicle_vin"))
    if not code:
        return None
    return code, vin


def coverage_identity_from_sig(signature: tuple | list) -> tuple[str, str] | None:
    """Return the coverage identity from the standard eleven-part signature."""
    values = list(signature)
    code = _sig_string(values[0] if len(values) > 0 else None)
    vin = _sig_string(values[3] if len(values) > 3 else None)
    if not code:
        return None
    return code, vin


def additional_interest_record_from_row(interest: Any) -> dict[str, Any]:
    """Stable additional-interest dict for persisted and incoming previews."""
    if isinstance(interest, dict):
        getter = interest.get
    else:
        getter = lambda key, default=None: getattr(interest, key, default)
    return {
        "name": _display_value(getter("name")),
        "address": _display_value(getter("address")),
        "interest_type": _display_value(getter("interest_type")),
    }


def additional_interest_compare_sig(interest: Any) -> tuple[str, str, str]:
    """Normalized additional-interest signature for multiset comparison."""
    record = additional_interest_record_from_row(interest)
    return (
        _sig_string(record.get("name")),
        _sig_string(record.get("address")),
        _sig_string(record.get("interest_type")),
    )


def policy_collection_payload(policy: Any) -> dict[str, list[dict[str, Any]]]:
    """Snapshot every persisted collection for truthful review diff display."""
    return {
        "vehicles": [
            vehicle_record_from_row(row) for row in (getattr(policy, "vehicles", None) or [])
        ],
        "drivers": [
            driver_record_from_row(row) for row in (getattr(policy, "drivers", None) or [])
        ],
        "coverages": [
            coverage_record_from_row(row) for row in (getattr(policy, "coverages", None) or [])
        ],
        "additional_interests": [
            additional_interest_record_from_row(row)
            for row in (getattr(policy, "additional_interests", None) or [])
        ],
    }
