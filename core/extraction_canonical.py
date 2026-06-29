"""Canonicalize extraction payloads for assembly output and accuracy comparison."""

from __future__ import annotations

import copy

from core.coverage_ontology import CoverageFamily
from core.policy_limits import apply_derived_limit_display
from utils.vehicle_utils import normalize_vin

_VEHICLE_BOUND_FAMILIES = frozenset({CoverageFamily.PHYSICAL_DAMAGE})


def bind_single_vehicle_coverage_vins(coverages: list, vehicles: list) -> None:
    """Attach the sole vehicle VIN to physical-damage rows when unambiguous."""
    if not isinstance(coverages, list) or not isinstance(vehicles, list):
        return
    if len(vehicles) != 1:
        return

    vin = normalize_vin((vehicles[0] or {}).get("vin"))
    if not vin:
        return

    for row in coverages:
        if not isinstance(row, dict):
            continue
        if row.get("vehicle_vin"):
            continue
        if row.get("family") not in _VEHICLE_BOUND_FAMILIES:
            continue
        row["vehicle_vin"] = vin


def canonicalize_extraction_payload(payload: dict) -> dict:
    """Return a deep copy with VIN binding and derived flat limit display."""
    canonical = copy.deepcopy(payload)
    coverages = canonical.get("coverages") or []
    vehicles = canonical.get("vehicles") or []
    policy = canonical.setdefault("policy", {})

    bind_single_vehicle_coverage_vins(coverages, vehicles)
    apply_derived_limit_display(policy, coverages)
    return canonical
