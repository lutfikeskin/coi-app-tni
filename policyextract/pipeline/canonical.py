"""Which auto coverages belong to one vehicle, and when the vehicle is beyond doubt."""

from __future__ import annotations

from policyextract._util.vehicle import normalize_vin, vin_for_storage

# A trailer interchange agreement can apply across the fleet. Do not infer
# vehicle scope from the physical_damage family or a substring such as COLL.
VEHICLE_REQUIRED_CODES = frozenset(
    {"APD", "COMP", "COLL", "GAP", "COLL_WAIVER", "TOWING_STORAGE", "RENTAL", "TOWING"}
)


def assign_sole_vehicle(coverages: list, vehicles: list) -> None:
    """Give unassigned vehicle coverages the policy's only vehicle.

    With two or more vehicles, the document or the operator must name one.
    """
    if not isinstance(coverages, list) or not isinstance(vehicles, list) or len(vehicles) != 1:
        return
    vin = normalize_vin(vehicles[0].get("vin")) if isinstance(vehicles[0], dict) else None
    if not vin:
        return
    for row in coverages:
        if not isinstance(row, dict) or vin_for_storage(row.get("vehicle_vin")):
            continue
        code = row.get("coverage_code")
        if isinstance(code, str) and code in VEHICLE_REQUIRED_CODES:
            row["vehicle_vin"] = vin
