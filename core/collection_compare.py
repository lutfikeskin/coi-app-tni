"""Shared canonical collection snapshots and signatures for policy comparison.

is_nullish and normalize_nullish_value live in policyextract._util.nullish.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field
from typing import Any

from policyextract._util.nullish import is_nullish, normalize_nullish_value
from policyextract._util.vehicle import normalize_vin
from policyextract.ontology.normalization import coerce_limit_int
from utils.text_utils import normalize_string

__all__ = [
    "UpdateImpact",
    "additional_interest_compare_sig",
    "additional_interest_record_from_row",
    "classification_identity",
    "collection_signatures",
    "coverage_compare_sig",
    "coverage_identity",
    "coverage_identity_from_sig",
    "coverage_record_from_row",
    "driver_compare_sig",
    "driver_record_from_row",
    "limit_reductions",
    "match_signatures",
    "normalize_driver_record",
    "policy_collection_payload",
    "row_deltas",
    "sig_bool",
    "stored_product_extensions",
    "update_impact",
    "vehicle_compare_sig",
    "vehicle_record_from_row",
]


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
            _first_present(
                getter("per_person"), limits.get("per_person"), getter("limit_per_person")
            )
        ),
        "per_accident": _display_value(
            _first_present(
                getter("per_accident"), limits.get("per_accident"), getter("limit_per_accident")
            )
        ),
        "per_occurrence": _display_value(
            _first_present(
                getter("per_occurrence"),
                limits.get("per_occurrence"),
                getter("limit_property_damage"),
            )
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
    vin = normalize_vin(record.get("vehicle_vin")) or ""
    if not code:
        return None
    return code, vin


def coverage_identity_from_sig(signature: tuple | list) -> tuple[str, str] | None:
    """Return the coverage identity from the standard eleven-part signature."""
    values = list(signature)
    code = _sig_string(values[0] if len(values) > 0 else None)
    vin = normalize_vin(values[3] if len(values) > 3 else None) or ""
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


def stored_product_extensions(extras) -> dict:
    try:
        parsed = json.loads(extras) if isinstance(extras, str) else extras
    except (ValueError, TypeError):
        return {}
    extensions = parsed.get("product_extensions") if isinstance(parsed, dict) else None
    return dict(extensions) if isinstance(extensions, dict) else {}


def classification_identity(row: dict) -> tuple[str, ...]:
    return tuple(
        _sig_string(row.get(key)) for key in ("class_code", "location_number", "description")
    )


def collection_signatures(kind: str, rows) -> list[tuple]:
    signature = {
        "vehicles": vehicle_compare_sig,
        "drivers": driver_compare_sig,
        "coverages": coverage_compare_sig,
        "additional_interests": additional_interest_compare_sig,
        "general_liability.classifications": classification_identity,
    }[kind]
    return [signature(row) for row in rows]


def _license_key(sig):
    number = sig[1]
    key = "".join(c for c in number if c.isalnum())
    return key if len(key) >= 5 and "*" not in number and "xxxx" not in key else None


def match_signatures(kind: str, current: list[tuple], incoming: list[tuple]) -> dict[int, int]:
    """Map target indices to current indices. Supply current rows in ascending ID order."""
    matches = {}
    used = set()

    def pair(key, *, unique=False):
        old_keys = [key(row) for row in current]
        new_keys = [key(row) for row in incoming]
        old_counts, new_counts = Counter(old_keys), Counter(new_keys)
        available = defaultdict(deque)
        for index, value in enumerate(old_keys):
            if value and index not in used:
                available[value].append(index)
        for index, value in enumerate(new_keys):
            if index in matches or not available.get(value):
                continue
            if unique and (old_counts[value] != 1 or new_counts[value] != 1):
                continue
            matches[index] = available[value].popleft()
            used.add(matches[index])

    if kind == "vehicles":
        pair(lambda sig: normalize_vin(sig[0]), unique=True)
        pair(lambda sig: sig[1:6] if not sig[0] else None)
    elif kind == "drivers":
        pair(_license_key, unique=True)
        pair(lambda sig: sig[0], unique=True)
    elif kind == "coverages":
        pair(coverage_identity_from_sig, unique=True)
    pair(tuple)
    if kind == "additional_interests":
        pair(lambda sig: (sig[0], sig[2]))
    return matches


@dataclass(frozen=True)
class UpdateImpact:
    removals: dict[str, int] = field(default_factory=dict)
    reductions: int = 0
    additions: int = 0

    @property
    def destructive(self) -> bool:
        return bool(self.removals or self.reductions)


def row_deltas(kind, old, new):
    """Pair history signatures (or GL records) using the persistence identity rules."""
    if kind == "general_liability.classifications":
        before, after = collection_signatures(kind, old), collection_signatures(kind, new)
    else:
        before, after = list(map(tuple, old)), list(map(tuple, new))
    matches = match_signatures(kind, before, after)
    surviving = {prior: index for index, prior in matches.items()}
    for index, row in enumerate(old):
        target = new[surviving[index]] if index in surviving else None
        if row != target:
            yield row, target
    for index, row in enumerate(new):
        if index not in matches:
            yield None, row


def limit_reductions(old, new) -> int:
    """Count reduced or cleared numeric limits, excluding deductibles and deleted rows."""
    if not old or not new:
        return 0
    return sum(
        str(before).isdigit() and (not str(after).isdigit() or int(after) < int(before))
        for before, after in zip(old[4:9], new[4:9])
    )


def update_impact(changes) -> UpdateImpact:
    """Count destructive schedule changes before display filtering and pagination."""
    removed = Counter()
    reductions = additions = 0
    for change in changes:
        kind = change["field"]
        before, after = change["old_value"], change["new_value"]
        if kind == "product_extensions":
            kind = "general_liability.classifications"
            before, after = before.get(kind) or [], after.get(kind) or []
        elif kind not in {"vehicles", "coverages", "drivers", "additional_interests"}:
            continue
        for old, new in row_deltas(kind, before, after):
            if new is None:
                removed[kind] += 1
            elif old is None:
                additions += 1
            elif kind == "coverages":
                reductions += limit_reductions(old, new)
    return UpdateImpact(dict(removed), reductions, additions)
