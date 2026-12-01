"""Canonical dict ↔ ORM helpers for coverage rows."""

from __future__ import annotations

from core.coverage_normalization import coerce_limit_int
from core.database import Coverage
from policyextract.ontology.limits import coverage_to_dict
from utils.vehicle_utils import normalize_vin

# coverage_to_dict is database-free and lives in policyextract.ontology.limits; it is
# re-exported here for compatibility. Remove in Milestone 9 of the extraction library
# ExecPlan.
__all__ = ["append_coverage_from_dict", "clone_coverage_row", "coverage_to_dict", "norm_vin"]


def norm_vin(vin: str | None) -> str | None:
    return normalize_vin(vin)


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
