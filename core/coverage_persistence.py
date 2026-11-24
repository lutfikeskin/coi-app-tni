"""Canonical dict ↔ ORM helpers for coverage rows."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from core.coverage_normalization import coerce_limit_int
from core.database import Coverage
from utils.vehicle_utils import normalize_vin

_COVERAGE_SCALAR_FIELDS = (
    "type",
    "coverage_code",
    "family",
    "per_person",
    "per_accident",
    "per_occurrence",
    "combined_single_limit",
    "aggregate",
    "deductible",
    "limit_per_person",
    "limit_per_accident",
    "limit_property_damage",
    "limit_descriptor",
)


def norm_vin(vin: str | None) -> str | None:
    return normalize_vin(vin)


def _first_limit_int(*values: Any) -> int | None:
    for value in values:
        coerced = coerce_limit_int(value)
        if coerced is not None:
            return coerced
    return None


def _set_if_changed(obj: Any, attr: str, value: Any) -> None:
    current = getattr(obj, attr)
    if type(current) is not type(value) or current != value:
        setattr(obj, attr, value)


def _propagate_policy_tenant(policy: Any, child: Any) -> None:
    tenant_id = getattr(policy, "tenant_id", None)
    if tenant_id is not None and hasattr(child, "tenant_id"):
        child.tenant_id = tenant_id


def coverage_to_dict(coverage: Any) -> dict:
    if isinstance(coverage, dict):
        return {
            **coverage,
            "limits": {
                **(coverage.get("limits") or {}),
                **{
                    key: coverage[key]
                    for key in (
                        "per_person",
                        "per_accident",
                        "per_occurrence",
                        "combined_single_limit",
                        "aggregate",
                    )
                    if coverage.get(key) is not None
                },
            },
        }
    limits = {
        "per_person": getattr(coverage, "per_person", None),
        "per_accident": getattr(coverage, "per_accident", None),
        "per_occurrence": getattr(coverage, "per_occurrence", None),
        "combined_single_limit": getattr(coverage, "combined_single_limit", None),
        "aggregate": getattr(coverage, "aggregate", None),
    }
    return {
        "coverage_code": getattr(coverage, "coverage_code", None),
        "family": getattr(coverage, "family", None),
        "type": getattr(coverage, "type", None),
        "display_name": getattr(coverage, "type", None),
        "limit_structure": getattr(coverage, "limit_structure", None),
        "limits": limits,
        "deductible": getattr(coverage, "deductible", None),
        "limit_descriptor": getattr(coverage, "limit_descriptor", None),
        "limit_per_person": getattr(coverage, "limit_per_person", None),
        "limit_per_accident": getattr(coverage, "limit_per_accident", None),
        "limit_property_damage": getattr(coverage, "limit_property_damage", None),
    }


def resolve_coverage_fields_from_dict(
    c: dict,
    vin_to_vehicle: Mapping[str, Any],
) -> dict[str, Any]:
    """Normalize a coverage dict into ORM attribute values for insert or in-place update."""
    limits = c.get("limits") if isinstance(c.get("limits"), dict) else {}
    per_person = _first_limit_int(c.get("per_person"), limits.get("per_person"))
    per_accident = _first_limit_int(c.get("per_accident"), limits.get("per_accident"))
    per_occ = _first_limit_int(c.get("per_occurrence"), limits.get("per_occurrence"))
    csl = _first_limit_int(c.get("combined_single_limit"), limits.get("combined_single_limit"))
    agg = _first_limit_int(c.get("aggregate"), limits.get("aggregate"))
    deductible = _first_limit_int(c.get("deductible"), limits.get("deductible"))

    matched_vehicle = None
    vv = c.get("vehicle_vin")
    if vv:
        normalized_vin = norm_vin(vv)
        if normalized_vin:
            matched_vehicle = vin_to_vehicle.get(normalized_vin)

    return {
        "type": c.get("type") or c.get("display_name"),
        "coverage_code": c.get("coverage_code"),
        "family": c.get("family"),
        "per_person": per_person,
        "per_accident": per_accident,
        "per_occurrence": per_occ,
        "combined_single_limit": csl,
        "aggregate": agg,
        "deductible": deductible,
        "limit_per_person": coerce_limit_int(c.get("limit_per_person")),
        "limit_per_accident": coerce_limit_int(c.get("limit_per_accident")),
        "limit_property_damage": coerce_limit_int(c.get("limit_property_damage")),
        "limit_descriptor": c.get("limit_descriptor"),
        "vehicle": matched_vehicle,
    }


def apply_coverage_fields(target: Coverage, fields: Mapping[str, Any]) -> Coverage:
    """Update an existing Coverage ORM row in place, preserving its primary key."""
    for field_name in _COVERAGE_SCALAR_FIELDS:
        _set_if_changed(target, field_name, fields[field_name])
    matched_vehicle = fields["vehicle"]
    if target.vehicle is not matched_vehicle:
        target.vehicle = matched_vehicle
    return target


def apply_coverage_from_dict(
    target: Coverage,
    c: dict,
    vin_to_vehicle: Mapping[str, Any],
) -> Coverage:
    """Update an existing Coverage row in place from a dict payload."""
    return apply_coverage_fields(target, resolve_coverage_fields_from_dict(c, vin_to_vehicle))


def append_coverage_from_dict(policy, c: dict, vin_to_vehicle: dict) -> Coverage:
    fields = resolve_coverage_fields_from_dict(c, vin_to_vehicle)
    cov = Coverage(**fields)
    _propagate_policy_tenant(policy, cov)
    policy.coverages.append(cov)
    return cov


def copy_coverage_fields(target: Coverage, source: Coverage, *, vehicle=None) -> Coverage:
    """Update an existing Coverage row in place from an ORM source row."""
    for field_name in _COVERAGE_SCALAR_FIELDS:
        _set_if_changed(target, field_name, getattr(source, field_name))
    if target.vehicle is not vehicle:
        target.vehicle = vehicle
    return target


def clone_coverage_row(source: Coverage, *, vehicle=None) -> Coverage:
    return Coverage(
        type=source.type,
        coverage_code=source.coverage_code,
        family=source.family,
        per_person=source.per_person,
        per_accident=source.per_accident,
        per_occurrence=source.per_occurrence,
        combined_single_limit=source.combined_single_limit,
        aggregate=source.aggregate,
        limit_per_person=source.limit_per_person,
        limit_per_accident=source.limit_per_accident,
        limit_property_damage=source.limit_property_damage,
        deductible=source.deductible,
        limit_descriptor=source.limit_descriptor,
        vehicle=vehicle,
    )
