"""Vehicle normalization and display helpers."""

from __future__ import annotations

from typing import Any

from utils.vehicle_utils import (
    format_vehicle_model_for_display,
    get_vehicle_model_for_display,
    normalize_vin,
    refine_vehicle_type,
)

# Canonical taxonomy aligned with refine_vehicle_type() output.
VEHICLE_TYPE_REGISTRY = [
    "Trailer",
    "Tractor",
    "Straight Truck",
    "Cargo Van",
    "Box Truck",
    "Dump Truck",
    "Tow Truck",
    "Flatbed Truck",
    "Refrigerated Truck",
    "Pickup",
    "Private Passenger Auto",
    "Truck",
]

LEGACY_VEHICLE_TYPE_MAP = {
    "Private Passenger": "Private Passenger Auto",
    "Van": "Cargo Van",
    "Bus": "Truck",
    "Motorcycle": "Private Passenger Auto",
    "Unknown": "Truck",
}


def map_legacy_vehicle_type(value: str | None) -> str | None:
    if not value:
        return None
    stripped = value.strip()
    if stripped in VEHICLE_TYPE_REGISTRY:
        return stripped
    return LEGACY_VEHICLE_TYPE_MAP.get(stripped, stripped)


def normalize_vehicle_record(vehicle: dict, *, skip_nhtsa: bool = False) -> dict:
    """Normalize a vehicle dict using refine_vehicle_type; persist enriched fields."""
    refined = refine_vehicle_type(
        year=vehicle.get("year"),
        make=vehicle.get("make"),
        model=vehicle.get("model"),
        vin=vehicle.get("vin"),
        extracted_type=vehicle.get("type") or vehicle.get("vehicle_type"),
        extracted_chassis=vehicle.get("chassis"),
        extracted_body=vehicle.get("body"),
        gvw=vehicle.get("gvw"),
        skip_nhtsa=skip_nhtsa,
    )
    out = dict(vehicle)
    out["type"] = refined["final_type"]
    out["vehicle_type"] = refined["final_type"]
    out["vin"] = normalize_vin(vehicle.get("vin")) or vehicle.get("vin")
    if refined.get("make"):
        out["make"] = refined["make"]
    if refined.get("model"):
        out["model"] = refined["model"]
    if refined.get("chassis"):
        out["chassis"] = refined["chassis"]
    if refined.get("body"):
        out["body"] = refined["body"]
    if refined.get("gvw"):
        out["gvw"] = refined["gvw"]
    return out


def _vehicle_value(vehicle: Any, field: str) -> Any:
    if isinstance(vehicle, dict):
        return vehicle.get(field)
    return getattr(vehicle, field, None)


def format_vehicle_label(vehicle: Any) -> str:
    """Human-readable vehicle label for grids and COI descriptions."""
    year = _vehicle_value(vehicle, "year")
    make = _vehicle_value(vehicle, "make") or ""
    model = get_vehicle_model_for_display(vehicle) or format_vehicle_model_for_display(
        _vehicle_value(vehicle, "model")
    )
    vtype = map_legacy_vehicle_type(
        _vehicle_value(vehicle, "vehicle_type") or _vehicle_value(vehicle, "type")
    )
    vin = _vehicle_value(vehicle, "vin") or ""

    parts = [str(p).strip() for p in (year, make, model) if p]
    label = " ".join(parts).strip()
    if vtype and vtype not in label:
        label = f"{label} ({vtype})" if label else vtype
    if vin and len(vin) >= 8:
        label = f"{label} VIN:{vin[-6:]}" if label else f"VIN:{vin}"
    return label or "Vehicle"
