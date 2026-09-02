"""Shared policy collection replacement for manual edits and re-extraction saves."""

from __future__ import annotations

from core.coverage_persistence import append_coverage_from_dict, clone_coverage_row, norm_vin
from core.database import AdditionalInterest, Driver, Policy, Vehicle
from core.policy_limits import derive_coverage_flags
from utils.vehicle_display import normalize_vehicle_record


def sync_policy_collections_from_dict(
    policy: Policy,
    payload: dict,
    collection_changes: dict,
    *,
    normalize_vehicles: bool = True,
) -> None:
    """Replace vehicles/drivers/coverages/interests on policy from dict payload."""
    if collection_changes.get("vehicles"):
        coverage_vehicle_vins = [
            (
                coverage,
                norm_vin(getattr(getattr(coverage, "vehicle", None), "vin", None)),
            )
            for coverage in policy.coverages
        ]
        policy.vehicles.clear()
        for vehicle in payload.get("vehicles", []):
            if isinstance(vehicle, dict) and normalize_vehicles:
                vehicle = normalize_vehicle_record(vehicle, skip_nhtsa=True)
            policy.vehicles.append(
                Vehicle(
                    year=vehicle.get("year"),
                    make=vehicle.get("make"),
                    model=vehicle.get("model"),
                    vin=vehicle.get("vin"),
                    gvw=vehicle.get("gvw"),
                    vehicle_type=vehicle.get("type") or vehicle.get("vehicle_type"),
                    chassis=vehicle.get("chassis"),
                    body=vehicle.get("body"),
                )
            )
        replacement_by_vin = {
            norm_vin(vehicle.vin): vehicle
            for vehicle in policy.vehicles
            if norm_vin(vehicle.vin)
        }
        for coverage, vehicle_vin in coverage_vehicle_vins:
            coverage.vehicle = replacement_by_vin.get(vehicle_vin)

    if collection_changes.get("drivers"):
        policy.drivers.clear()
        for driver in payload.get("drivers", []):
            policy.drivers.append(
                Driver(
                    full_name=driver.get("full_name"),
                    license_number=driver.get("license_number"),
                    is_excluded=driver.get("is_excluded"),
                )
            )

    if collection_changes.get("additional_interests"):
        policy.additional_interests.clear()
        for interest in payload.get("additional_interests", []):
            policy.additional_interests.append(
                AdditionalInterest(
                    name=interest.get("name"),
                    address=interest.get("address"),
                    interest_type=interest.get("interest_type"),
                )
            )

    if collection_changes.get("coverages"):
        policy.coverages.clear()
        vin_to_vehicle = {}
        for vehicle in policy.vehicles:
            normalized_vin = norm_vin(getattr(vehicle, "vin", None))
            if normalized_vin:
                vin_to_vehicle[normalized_vin] = vehicle
        for coverage in payload.get("coverages", []):
            if isinstance(coverage, dict):
                append_coverage_from_dict(policy, coverage, vin_to_vehicle)
        derive_coverage_flags(policy)


def sync_policy_collections_from_orm(
    policy: Policy,
    source_policy: Policy,
    collection_changes: dict,
) -> None:
    """Replace collections on policy from ORM-attached source policy (re-extraction)."""
    if collection_changes.get("vehicles"):
        policy.vehicles.clear()
        for vehicle in source_policy.vehicles:
            policy.vehicles.append(
                Vehicle(
                    year=vehicle.year,
                    make=vehicle.make,
                    model=vehicle.model,
                    vin=vehicle.vin,
                    gvw=vehicle.gvw,
                    vehicle_type=vehicle.vehicle_type,
                    chassis=vehicle.chassis,
                    body=vehicle.body,
                )
            )

    if collection_changes.get("coverages"):
        policy.coverages.clear()
        vin_map = {
            str(vehicle.vin).strip().upper(): vehicle
            for vehicle in policy.vehicles
            if getattr(vehicle, "vin", None)
        }
        for coverage in source_policy.coverages:
            matched_vehicle = None
            if coverage.vehicle is not None and getattr(coverage.vehicle, "vin", None):
                matched_vehicle = vin_map.get(str(coverage.vehicle.vin).strip().upper())
            policy.coverages.append(clone_coverage_row(coverage, vehicle=matched_vehicle))
        derive_coverage_flags(policy)

    if collection_changes.get("drivers"):
        policy.drivers.clear()
        for driver in source_policy.drivers:
            policy.drivers.append(
                Driver(
                    full_name=driver.full_name,
                    license_number=driver.license_number,
                    is_excluded=driver.is_excluded,
                )
            )

    if collection_changes.get("additional_interests"):
        policy.additional_interests.clear()
        for interest in source_policy.additional_interests:
            policy.additional_interests.append(
                AdditionalInterest(
                    name=interest.name,
                    address=interest.address,
                    interest_type=interest.interest_type,
                )
            )
