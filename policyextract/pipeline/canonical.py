"""Bind the sole vehicle VIN to vehicle-bound coverage rows during assembly."""

from __future__ import annotations

from policyextract._util.vehicle import normalize_vin
from policyextract.ontology.registry import CoverageFamily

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
