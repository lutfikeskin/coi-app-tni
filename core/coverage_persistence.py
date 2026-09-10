"""Canonical dict ↔ ORM helpers for coverage rows."""

from __future__ import annotations

from typing import Any

from core.coverage_normalization import coerce_limit_int
from core.database import Coverage
from utils.vehicle_utils import normalize_vin


def norm_vin(vin: str | None) -> str | None:
    return normalize_vin(vin)


def coverage_to_dict(coverage: Any) -> dict:
    if isinstance(coverage, dict):
        return {
            **coverage,
            "limits": {
                **(coverage.get("limits") or {}),
                **{key: coverage[key] for key in (
                    "per_person", "per_accident", "per_occurrence",
                    "combined_single_limit", "aggregate",
                ) if coverage.get(key) is not None},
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


def append_coverage_from_dict(policy, c: dict, vin_to_vehicle: dict) -> Coverage:
    limits = c.get("limits") if isinstance(c.get("limits"), dict) else {}
    per_person = coerce_limit_int(c.get("per_person") or limits.get("per_person"))
    per_accident = coerce_limit_int(c.get("per_accident") or limits.get("per_accident"))
    per_occ = coerce_limit_int(c.get("per_occurrence") or limits.get("per_occurrence"))
    csl = coerce_limit_int(c.get("combined_single_limit") or limits.get("combined_single_limit"))
    agg = coerce_limit_int(c.get("aggregate") or limits.get("aggregate"))

    matched_vehicle = None
    vv = c.get("vehicle_vin")
    if vv:
        normalized_vin = norm_vin(vv)
        if normalized_vin:
            matched_vehicle = vin_to_vehicle.get(normalized_vin)

    cov = Coverage(
        type=c.get("type") or c.get("display_name"),
        coverage_code=c.get("coverage_code"),
        family=c.get("family"),
        per_person=per_person,
        per_accident=per_accident,
        per_occurrence=per_occ,
        combined_single_limit=csl,
        aggregate=agg,
        deductible=coerce_limit_int(c.get("deductible")),
        limit_per_person=coerce_limit_int(c.get("limit_per_person")),
        limit_per_accident=coerce_limit_int(c.get("limit_per_accident")),
        limit_property_damage=coerce_limit_int(c.get("limit_property_damage")),
        limit_descriptor=c.get("limit_descriptor"),
        vehicle=matched_vehicle,
    )
    policy.coverages.append(cov)
    return cov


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
