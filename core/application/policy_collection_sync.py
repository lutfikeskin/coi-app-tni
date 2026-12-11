"""Shared policy collection upsert sync for manual edits and re-extraction saves."""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Iterable, Mapping
from typing import Any

from core.collection_compare import normalize_nullish_value, sig_bool
from core.coverage_persistence import (
    apply_coverage_fields,
    clone_coverage_row,
    copy_coverage_fields,
    norm_vin,
    resolve_coverage_fields_from_dict,
)
from core.database import AdditionalInterest, Coverage, Driver, Policy, Vehicle
from core.policy_limits import derive_coverage_flags
from utils.vehicle_display import normalize_vehicle_record
from utils.vehicle_utils import NULLISH_VIN_VALUES


def _set_if_changed(obj: Any, attr: str, value: Any) -> None:
    current = getattr(obj, attr)
    if type(current) is not type(value) or current != value:
        setattr(obj, attr, value)


def _propagate_tenant(policy: Policy, child: Any) -> None:
    tenant_id = getattr(policy, "tenant_id", None)
    if tenant_id is not None and hasattr(child, "tenant_id"):
        child.tenant_id = tenant_id


def _ordered_existing[T](rows: Iterable[T]) -> list[T]:
    return sorted(
        rows,
        key=lambda row: (getattr(row, "id", None) is None, getattr(row, "id", None) or 0),
    )


def _pop_unmatched[T](queue: deque[T] | None, matched_ids: set[int]) -> T | None:
    if not queue:
        return None
    while queue:
        candidate = queue.popleft()
        if id(candidate) not in matched_ids:
            return candidate
    return None


def _norm_key_str(value: Any) -> str:
    value = normalize_nullish_value(value)
    if value is None:
        return ""
    return " ".join(str(value).strip().split()).casefold()


def _norm_optional_key(value: Any) -> str | None:
    normalized = _norm_key_str(value)
    return normalized or None


def _norm_key_int(value: Any) -> int | None:
    value = normalize_nullish_value(value)
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    try:
        text = str(value).strip()
        return int(text) if text else None
    except (ValueError, TypeError):
        return None


def _vehicle_vin_key(vin: Any) -> str | None:
    strict = norm_vin(vin)
    if strict:
        return strict
    value = normalize_nullish_value(vin)
    if value is None:
        return None
    cleaned = str(value).strip().upper()
    if not cleaned or cleaned in NULLISH_VIN_VALUES:
        return None
    return cleaned


def _vehicle_composite_key(
    *,
    year: Any,
    make: Any,
    model: Any,
    vehicle_type: Any,
    gvw: Any,
    chassis: Any,
    body: Any,
) -> tuple[int | None, str, str, str, int | None, str, str]:
    return (
        _norm_key_int(year),
        _norm_key_str(make),
        _norm_key_str(model),
        _norm_key_str(vehicle_type),
        _norm_key_int(gvw),
        _norm_key_str(chassis),
        _norm_key_str(body),
    )


def _apply_vehicle_fields(target: Vehicle, item: Mapping[str, Any]) -> None:
    vehicle_type = item.get("type") or item.get("vehicle_type")
    _set_if_changed(target, "year", item.get("year"))
    _set_if_changed(target, "make", item.get("make"))
    _set_if_changed(target, "model", item.get("model"))
    _set_if_changed(target, "vin", item.get("vin"))
    _set_if_changed(target, "gvw", item.get("gvw"))
    _set_if_changed(target, "vehicle_type", vehicle_type)
    _set_if_changed(target, "chassis", item.get("chassis"))
    _set_if_changed(target, "body", item.get("body"))


def _resolve_existing_coverage_vehicle(
    coverage: Coverage,
    vehicles_by_id: Mapping[int, Vehicle],
) -> Vehicle | None:
    attached = getattr(coverage, "vehicle", None)
    if attached is not None:
        return attached
    vehicle_id = getattr(coverage, "vehicle_id", None)
    if vehicle_id is not None:
        return vehicles_by_id.get(vehicle_id)
    return None


def _sync_vehicles_from_dicts(
    policy: Policy,
    incoming_raw: Iterable[Any],
    *,
    normalize_vehicles: bool,
) -> tuple[list[Vehicle], set[int]]:
    incoming: list[dict[str, Any]] = []
    for raw in incoming_raw:
        if not isinstance(raw, Mapping):
            continue
        item = (
            normalize_vehicle_record(dict(raw), skip_nhtsa=True)
            if normalize_vehicles
            else dict(raw)
        )
        incoming.append(item)

    existing = _ordered_existing(policy.vehicles)
    by_vin: dict[str, deque[Vehicle]] = defaultdict(deque)
    by_composite: dict[tuple[Any, ...], deque[Vehicle]] = defaultdict(deque)
    for row in existing:
        vin_key = _vehicle_vin_key(row.vin)
        if vin_key is not None:
            by_vin[vin_key].append(row)
        else:
            comp_key = _vehicle_composite_key(
                year=row.year,
                make=row.make,
                model=row.model,
                vehicle_type=row.vehicle_type,
                gvw=row.gvw,
                chassis=row.chassis,
                body=row.body,
            )
            by_composite[comp_key].append(row)

    matched_by_index: list[Vehicle | None] = [None] * len(incoming)
    matched_ids: set[int] = set()

    # Pass 1: match by normalized non-empty VIN first.
    for idx, item in enumerate(incoming):
        vin_key = _vehicle_vin_key(item.get("vin"))
        if vin_key is None:
            continue
        candidate = _pop_unmatched(by_vin.get(vin_key), matched_ids)
        if candidate is not None:
            matched_by_index[idx] = candidate
            matched_ids.add(id(candidate))

    # Pass 2: match VIN-less vehicles by deterministic composite key (FIFO for duplicates).
    for idx, item in enumerate(incoming):
        if matched_by_index[idx] is not None:
            continue
        if _vehicle_vin_key(item.get("vin")) is not None:
            continue
        comp_key = _vehicle_composite_key(
            year=item.get("year"),
            make=item.get("make"),
            model=item.get("model"),
            vehicle_type=item.get("type") or item.get("vehicle_type"),
            gvw=item.get("gvw"),
            chassis=item.get("chassis"),
            body=item.get("body"),
        )
        candidate = _pop_unmatched(by_composite.get(comp_key), matched_ids)
        if candidate is not None:
            matched_by_index[idx] = candidate
            matched_ids.add(id(candidate))

    new_rows: list[Vehicle] = []
    for idx, item in enumerate(incoming):
        existing_row = matched_by_index[idx]
        if existing_row is not None:
            _apply_vehicle_fields(existing_row, item)
        else:
            new_row = Vehicle(
                year=item.get("year"),
                make=item.get("make"),
                model=item.get("model"),
                vin=item.get("vin"),
                gvw=item.get("gvw"),
                vehicle_type=item.get("type") or item.get("vehicle_type"),
                chassis=item.get("chassis"),
                body=item.get("body"),
            )
            _propagate_tenant(policy, new_row)
            new_rows.append(new_row)

    removed_ids: set[int] = set()
    for old_row in existing:
        if id(old_row) not in matched_ids:
            policy.vehicles.remove(old_row)
            removed_ids.add(id(old_row))

    for new_row in new_rows:
        policy.vehicles.append(new_row)

    return existing, removed_ids


def _normalize_is_excluded(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return sig_bool(value) == "1"


def _sync_drivers_from_dicts(policy: Policy, incoming_raw: Iterable[Any]) -> None:
    incoming = [dict(raw) for raw in incoming_raw if isinstance(raw, Mapping)]
    existing = _ordered_existing(policy.drivers)

    by_license: dict[str, deque[Driver]] = defaultdict(deque)
    by_name_excluded: dict[tuple[str, bool], deque[Driver]] = defaultdict(deque)
    by_name: dict[str, deque[Driver]] = defaultdict(deque)
    for row in existing:
        license_key = _norm_optional_key(row.license_number)
        if license_key is not None:
            by_license[license_key].append(row)
        name_key = _norm_optional_key(row.full_name)
        if name_key is not None:
            by_name_excluded[(name_key, bool(row.is_excluded))].append(row)
            by_name[name_key].append(row)

    matched_by_index: list[Driver | None] = [None] * len(incoming)
    matched_ids: set[int] = set()

    # Pass 1: match by normalized non-empty license_number.
    for idx, item in enumerate(incoming):
        license_key = _norm_optional_key(item.get("license_number"))
        if license_key is None:
            continue
        candidate = _pop_unmatched(by_license.get(license_key), matched_ids)
        if candidate is not None:
            matched_by_index[idx] = candidate
            matched_ids.add(id(candidate))

    # Pass 2: match by (normalized full_name, is_excluded) so duplicate names stay stable.
    for idx, item in enumerate(incoming):
        if matched_by_index[idx] is not None:
            continue
        name_key = _norm_optional_key(item.get("full_name"))
        if name_key is None:
            continue
        is_excluded = _normalize_is_excluded(item.get("is_excluded"))
        candidate = _pop_unmatched(by_name_excluded.get((name_key, is_excluded)), matched_ids)
        if candidate is not None:
            matched_by_index[idx] = candidate
            matched_ids.add(id(candidate))

    # Pass 3: fall back to normalized full_name (FIFO queue for duplicates).
    for idx, item in enumerate(incoming):
        if matched_by_index[idx] is not None:
            continue
        name_key = _norm_optional_key(item.get("full_name"))
        if name_key is None:
            continue
        candidate = _pop_unmatched(by_name.get(name_key), matched_ids)
        if candidate is not None:
            matched_by_index[idx] = candidate
            matched_ids.add(id(candidate))

    new_rows: list[Driver] = []
    for idx, item in enumerate(incoming):
        existing_row = matched_by_index[idx]
        is_excluded = _normalize_is_excluded(item.get("is_excluded"))
        if existing_row is not None:
            _set_if_changed(existing_row, "full_name", item.get("full_name"))
            _set_if_changed(existing_row, "license_number", item.get("license_number"))
            _set_if_changed(existing_row, "is_excluded", is_excluded)
        else:
            new_row = Driver(
                full_name=item.get("full_name"),
                license_number=item.get("license_number"),
                is_excluded=is_excluded,
            )
            _propagate_tenant(policy, new_row)
            new_rows.append(new_row)

    for old_row in existing:
        if id(old_row) not in matched_ids:
            policy.drivers.remove(old_row)

    for new_row in new_rows:
        policy.drivers.append(new_row)


def _sync_additional_interests_from_dicts(policy: Policy, incoming_raw: Iterable[Any]) -> None:
    incoming = [dict(raw) for raw in incoming_raw if isinstance(raw, Mapping)]
    existing = _ordered_existing(policy.additional_interests)

    by_full: dict[tuple[str, str, str], deque[AdditionalInterest]] = defaultdict(deque)
    by_type_name: dict[tuple[str, str], deque[AdditionalInterest]] = defaultdict(deque)
    for row in existing:
        type_key = _norm_key_str(row.interest_type)
        name_key = _norm_key_str(row.name)
        addr_key = _norm_key_str(row.address)
        by_full[(type_key, name_key, addr_key)].append(row)
        by_type_name[(type_key, name_key)].append(row)

    matched_by_index: list[AdditionalInterest | None] = [None] * len(incoming)
    matched_ids: set[int] = set()

    # Pass 1: disambiguate duplicate (interest_type, name) rows by normalized address first.
    for idx, item in enumerate(incoming):
        full_key = (
            _norm_key_str(item.get("interest_type")),
            _norm_key_str(item.get("name")),
            _norm_key_str(item.get("address")),
        )
        candidate = _pop_unmatched(by_full.get(full_key), matched_ids)
        if candidate is not None:
            matched_by_index[idx] = candidate
            matched_ids.add(id(candidate))

    # Pass 2: match by normalized (interest_type, name) so address edits keep the same PK.
    for idx, item in enumerate(incoming):
        if matched_by_index[idx] is not None:
            continue
        type_name_key = (
            _norm_key_str(item.get("interest_type")),
            _norm_key_str(item.get("name")),
        )
        candidate = _pop_unmatched(by_type_name.get(type_name_key), matched_ids)
        if candidate is not None:
            matched_by_index[idx] = candidate
            matched_ids.add(id(candidate))

    new_rows: list[AdditionalInterest] = []
    for idx, item in enumerate(incoming):
        existing_row = matched_by_index[idx]
        if existing_row is not None:
            _set_if_changed(existing_row, "name", item.get("name"))
            _set_if_changed(existing_row, "address", item.get("address"))
            _set_if_changed(existing_row, "interest_type", item.get("interest_type"))
        else:
            new_row = AdditionalInterest(
                name=item.get("name"),
                address=item.get("address"),
                interest_type=item.get("interest_type"),
            )
            _propagate_tenant(policy, new_row)
            new_rows.append(new_row)

    for old_row in existing:
        if id(old_row) not in matched_ids:
            policy.additional_interests.remove(old_row)

    for new_row in new_rows:
        policy.additional_interests.append(new_row)


def _coverage_code_key(coverage_code: Any, coverage_type: Any) -> str:
    code = _norm_key_str(coverage_code)
    if code:
        return f"code:{code}"
    ctype = _norm_key_str(coverage_type)
    if ctype:
        return f"type:{ctype}"
    return ""


def _coverage_vehicle_key(vehicle: Vehicle | None) -> tuple[str, int] | None:
    return ("veh", id(vehicle)) if vehicle is not None else None


def _coverage_limits_sig_from_orm(coverage: Coverage) -> tuple[int | None, ...]:
    return (
        coverage.per_person,
        coverage.per_accident,
        coverage.per_occurrence,
        coverage.combined_single_limit,
        coverage.aggregate,
        coverage.deductible,
    )


def _coverage_limits_sig_from_fields(fields: Mapping[str, Any]) -> tuple[int | None, ...]:
    return (
        fields["per_person"],
        fields["per_accident"],
        fields["per_occurrence"],
        fields["combined_single_limit"],
        fields["aggregate"],
        fields["deductible"],
    )


def _match_existing_coverages(
    existing: list[Coverage],
    incoming_keys: list[tuple[str, tuple[str, int] | None, str, tuple[int | None, ...]]],
    original_cov_vehicles: Mapping[int, Vehicle | None],
) -> tuple[list[Coverage | None], set[int]]:
    by_exact: dict[tuple[Any, ...], deque[Coverage]] = defaultdict(deque)
    by_code_veh_desc: dict[tuple[Any, ...], deque[Coverage]] = defaultdict(deque)
    by_code_veh: dict[tuple[Any, ...], deque[Coverage]] = defaultdict(deque)

    for row in existing:
        orig_veh = original_cov_vehicles.get(id(row))
        veh_key = _coverage_vehicle_key(orig_veh)
        code_key = _coverage_code_key(row.coverage_code, row.type)
        desc_key = _norm_key_str(row.limit_descriptor)
        limits_sig = _coverage_limits_sig_from_orm(row)

        by_exact[(code_key, veh_key, desc_key, limits_sig)].append(row)
        if desc_key:
            by_code_veh_desc[(code_key, veh_key, desc_key)].append(row)
        by_code_veh[(code_key, veh_key)].append(row)

    matched_by_index: list[Coverage | None] = [None] * len(incoming_keys)
    matched_ids: set[int] = set()

    # Pass 1: exact (code/type, vehicle, limit_descriptor, limits) match (order-independent).
    for idx, exact_key in enumerate(incoming_keys):
        candidate = _pop_unmatched(by_exact.get(exact_key), matched_ids)
        if candidate is not None:
            matched_by_index[idx] = candidate
            matched_ids.add(id(candidate))

    # Pass 2: match by (code/type, vehicle, limit_descriptor) when descriptor is non-empty.
    for idx, (code_key, veh_key, desc_key, _limits_sig) in enumerate(incoming_keys):
        if matched_by_index[idx] is not None or not desc_key:
            continue
        candidate = _pop_unmatched(by_code_veh_desc.get((code_key, veh_key, desc_key)), matched_ids)
        if candidate is not None:
            matched_by_index[idx] = candidate
            matched_ids.add(id(candidate))

    # Pass 3: match by (code/type, vehicle) FIFO so limit/deductible edits keep the same PK.
    for idx, (code_key, veh_key, _desc_key, _limits_sig) in enumerate(incoming_keys):
        if matched_by_index[idx] is not None:
            continue
        candidate = _pop_unmatched(by_code_veh.get((code_key, veh_key)), matched_ids)
        if candidate is not None:
            matched_by_index[idx] = candidate
            matched_ids.add(id(candidate))

    return matched_by_index, matched_ids


def _sync_coverages_from_dicts(
    policy: Policy,
    incoming_raw: Iterable[Any],
    *,
    vin_to_vehicle: Mapping[str, Vehicle],
    original_cov_vehicles: Mapping[int, Vehicle | None],
) -> None:
    resolved_incoming = [
        resolve_coverage_fields_from_dict(item, vin_to_vehicle)
        for item in incoming_raw
        if isinstance(item, dict)
    ]
    existing = _ordered_existing(policy.coverages)

    incoming_keys = [
        (
            _coverage_code_key(fields["coverage_code"], fields["type"]),
            _coverage_vehicle_key(fields["vehicle"]),
            _norm_key_str(fields["limit_descriptor"]),
            _coverage_limits_sig_from_fields(fields),
        )
        for fields in resolved_incoming
    ]
    matched_by_index, matched_ids = _match_existing_coverages(
        existing,
        incoming_keys,
        original_cov_vehicles,
    )

    new_rows: list[Coverage] = []
    for idx, fields in enumerate(resolved_incoming):
        existing_row = matched_by_index[idx]
        if existing_row is not None:
            apply_coverage_fields(existing_row, fields)
        else:
            new_row = Coverage(**fields)
            _propagate_tenant(policy, new_row)
            new_rows.append(new_row)

    for old_row in existing:
        if id(old_row) not in matched_ids:
            policy.coverages.remove(old_row)

    for new_row in new_rows:
        policy.coverages.append(new_row)

    derive_coverage_flags(policy)


def _snapshot_coverage_vehicles(
    policy: Policy,
    existing_vehicles: Iterable[Vehicle],
) -> dict[int, Vehicle | None]:
    vehicles_by_id = {
        vehicle.id: vehicle
        for vehicle in existing_vehicles
        if getattr(vehicle, "id", None) is not None
    }
    return {
        id(coverage): _resolve_existing_coverage_vehicle(coverage, vehicles_by_id)
        for coverage in policy.coverages
    }


def _relink_coverages_after_vehicle_removals(
    policy: Policy,
    original_cov_vehicles: Mapping[int, Vehicle | None],
    removed_vehicle_ids: set[int],
) -> None:
    if not removed_vehicle_ids:
        return
    replacement_by_vin: dict[str, Vehicle] = {}
    for vehicle in _ordered_existing(policy.vehicles):
        normalized_vin = norm_vin(getattr(vehicle, "vin", None))
        if normalized_vin:
            replacement_by_vin.setdefault(normalized_vin, vehicle)

    for coverage in policy.coverages:
        attached = original_cov_vehicles.get(id(coverage))
        if attached is not None and id(attached) in removed_vehicle_ids:
            old_vin = norm_vin(getattr(attached, "vin", None))
            coverage.vehicle = replacement_by_vin.get(old_vin) if old_vin else None


def sync_policy_collections_from_dict(
    policy: Policy,
    payload: dict,
    collection_changes: dict,
    *,
    normalize_vehicles: bool = True,
) -> None:
    """In-place stable-PK upsert sync for policy child collections from dict payload."""
    existing_vehicles_before = _ordered_existing(policy.vehicles)
    original_cov_vehicles = _snapshot_coverage_vehicles(policy, existing_vehicles_before)

    if collection_changes.get("vehicles"):
        # Keep existing_vehicles_before alive through coverage sync so object ids stay unique.
        _kept_ref, removed_vehicle_ids = _sync_vehicles_from_dicts(
            policy,
            payload.get("vehicles") or [],
            normalize_vehicles=normalize_vehicles,
        )
        _relink_coverages_after_vehicle_removals(
            policy,
            original_cov_vehicles,
            removed_vehicle_ids,
        )

    if collection_changes.get("drivers"):
        _sync_drivers_from_dicts(policy, payload.get("drivers") or [])

    if collection_changes.get("additional_interests"):
        _sync_additional_interests_from_dicts(policy, payload.get("additional_interests") or [])

    if collection_changes.get("coverages"):
        vin_to_vehicle: dict[str, Vehicle] = {}
        for vehicle in _ordered_existing(policy.vehicles):
            normalized_vin = norm_vin(getattr(vehicle, "vin", None))
            if normalized_vin:
                vin_to_vehicle.setdefault(normalized_vin, vehicle)
        _sync_coverages_from_dicts(
            policy,
            payload.get("coverages") or [],
            vin_to_vehicle=vin_to_vehicle,
            original_cov_vehicles=original_cov_vehicles,
        )


def sync_policy_collections_from_orm(
    policy: Policy,
    source_policy: Policy,
    collection_changes: dict,
) -> None:
    """In-place stable-PK upsert sync from an ORM-attached source policy (re-extraction)."""
    existing_vehicles_before = _ordered_existing(policy.vehicles)
    original_cov_vehicles = _snapshot_coverage_vehicles(policy, existing_vehicles_before)

    if collection_changes.get("vehicles"):
        source_vehicle_dicts = [
            {
                "year": vehicle.year,
                "make": vehicle.make,
                "model": vehicle.model,
                "vin": vehicle.vin,
                "gvw": vehicle.gvw,
                "vehicle_type": vehicle.vehicle_type,
                "chassis": vehicle.chassis,
                "body": vehicle.body,
            }
            for vehicle in source_policy.vehicles
        ]
        _kept_ref, removed_vehicle_ids = _sync_vehicles_from_dicts(
            policy,
            source_vehicle_dicts,
            normalize_vehicles=False,
        )
        _relink_coverages_after_vehicle_removals(
            policy,
            original_cov_vehicles,
            removed_vehicle_ids,
        )

    if collection_changes.get("coverages"):
        vin_map: dict[str, Vehicle] = {}
        for vehicle in _ordered_existing(policy.vehicles):
            if getattr(vehicle, "vin", None):
                vin_map.setdefault(str(vehicle.vin).strip().upper(), vehicle)

        source_coverages = list(source_policy.coverages)
        resolved_pairs: list[tuple[Coverage, Vehicle | None]] = []
        incoming_keys: list[tuple[str, tuple[str, int] | None, str, tuple[int | None, ...]]] = []
        for coverage in source_coverages:
            matched_vehicle = None
            if coverage.vehicle is not None and getattr(coverage.vehicle, "vin", None):
                matched_vehicle = vin_map.get(str(coverage.vehicle.vin).strip().upper())
            resolved_pairs.append((coverage, matched_vehicle))
            incoming_keys.append(
                (
                    _coverage_code_key(coverage.coverage_code, coverage.type),
                    _coverage_vehicle_key(matched_vehicle),
                    _norm_key_str(coverage.limit_descriptor),
                    _coverage_limits_sig_from_orm(coverage),
                )
            )

        existing_coverages = _ordered_existing(policy.coverages)
        matched_by_index, matched_ids = _match_existing_coverages(
            existing_coverages,
            incoming_keys,
            original_cov_vehicles,
        )

        new_coverages: list[Coverage] = []
        for idx, (source_cov, matched_vehicle) in enumerate(resolved_pairs):
            existing_row = matched_by_index[idx]
            if existing_row is not None:
                copy_coverage_fields(existing_row, source_cov, vehicle=matched_vehicle)
            else:
                cloned = clone_coverage_row(source_cov, vehicle=matched_vehicle)
                _propagate_tenant(policy, cloned)
                new_coverages.append(cloned)

        for old_row in existing_coverages:
            if id(old_row) not in matched_ids:
                policy.coverages.remove(old_row)

        for new_row in new_coverages:
            policy.coverages.append(new_row)

        derive_coverage_flags(policy)

    if collection_changes.get("drivers"):
        source_driver_dicts = [
            {
                "full_name": driver.full_name,
                "license_number": driver.license_number,
                "is_excluded": driver.is_excluded,
            }
            for driver in source_policy.drivers
        ]
        _sync_drivers_from_dicts(policy, source_driver_dicts)

    if collection_changes.get("additional_interests"):
        source_interest_dicts = [
            {
                "name": interest.name,
                "address": interest.address,
                "interest_type": interest.interest_type,
            }
            for interest in source_policy.additional_interests
        ]
        _sync_additional_interests_from_dicts(policy, source_interest_dicts)
