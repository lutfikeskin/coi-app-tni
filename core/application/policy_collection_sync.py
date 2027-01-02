"""Synchronize a full policy projection without replacing surviving child rows."""

from __future__ import annotations

from sqlalchemy.orm import object_session

from core.collection_compare import (
    collection_signatures,
    coverage_record_from_row,
    match_signatures,
    policy_collection_payload,
)
from core.database import AdditionalInterest, Coverage, Driver, Policy, Vehicle
from core.policy_limits import derive_coverage_flags
from policyextract._util.vehicle import vin_for_storage
from policyextract.ontology.normalization import coerce_limit_int
from utils.vehicle_display import normalize_vehicle_record


def _sync(rows, incoming, kind, model, values, *, prior_signatures=None):
    current = sorted(rows, key=lambda row: row.id or 0)
    matches = match_signatures(
        kind,
        prior_signatures if prior_signatures is not None else collection_signatures(kind, current),
        collection_signatures(kind, incoming),
    )
    target = []
    for index, data in enumerate(incoming):
        row = current[matches[index]] if index in matches else model()
        for field, value in values(data).items():
            setattr(row, field, value)
        target.append(row)
    # SQLAlchemy's bulk replacement retains identical instances and orphans
    # only rows absent from the target, including on an explicit editor clear.
    rows[:] = target


def _vehicle_values(data):
    return {
        **{
            key: data.get(key) for key in ("year", "make", "model", "vin", "gvw", "chassis", "body")
        },
        "vehicle_type": data.get("vehicle_type") or data.get("type"),
    }


def _coverage_values(data, vin_to_vehicle):
    record = coverage_record_from_row(data)
    vehicle = vin_to_vehicle.get(vin_for_storage(record.pop("vehicle_vin")))
    for key in (
        "per_person",
        "per_accident",
        "per_occurrence",
        "combined_single_limit",
        "aggregate",
        "deductible",
        "limit_per_person",
        "limit_per_accident",
        "limit_property_damage",
    ):
        record[key] = coerce_limit_int(record.get(key, data.get(key)))
    return {**record, "vehicle": vehicle}


def sync_policy_collections_from_dict(
    policy: Policy,
    payload: dict,
    collection_changes: dict,
    *,
    normalize_vehicles: bool = True,
) -> None:
    """Apply the exact requested child state in FK order; no extraction decisions here."""
    # Deleting a vehicle nulls its coverage FKs on flush. Capture the original
    # scope first so that such a row cannot masquerade as policy-wide.
    prior = sorted(policy.coverages, key=lambda row: row.id or 0)
    signatures = collection_signatures("coverages", prior)
    if collection_changes.get("vehicles"):
        vehicles = payload.get("vehicles", [])
        if normalize_vehicles:
            vehicles = [normalize_vehicle_record(v, skip_nhtsa=True) for v in vehicles]
        _sync(policy.vehicles, vehicles, "vehicles", Vehicle, _vehicle_values)
        session = object_session(policy)
        if session is not None:
            session.flush()

    vin_to_vehicle = {vin: v for v in policy.vehicles if (vin := vin_for_storage(v.vin))}
    if collection_changes.get("coverages"):
        _sync(
            policy.coverages,
            payload.get("coverages", []),
            "coverages",
            Coverage,
            lambda row: _coverage_values(row, vin_to_vehicle),
            prior_signatures=signatures,
        )
        derive_coverage_flags(policy)
    elif collection_changes.get("vehicles"):
        for coverage, sig in zip(prior, signatures, strict=True):
            coverage.vehicle = vin_to_vehicle.get(vin_for_storage(sig[3]))

    for kind, model, fields in (
        ("drivers", Driver, ("full_name", "license_number", "is_excluded")),
        ("additional_interests", AdditionalInterest, ("name", "address", "interest_type")),
    ):
        if collection_changes.get(kind):
            _sync(
                getattr(policy, kind),
                payload.get(kind, []),
                kind,
                model,
                lambda row, fields=fields: {key: row.get(key) for key in fields},
            )


def sync_policy_collections_from_orm(
    policy: Policy,
    source_policy: Policy,
    collection_changes: dict,
) -> None:
    """Use the same identity rules for ORM and dictionary projections."""
    payload = policy_collection_payload(source_policy)
    for data, row in zip(payload["coverages"], source_policy.coverages, strict=True):
        for field in ("limit_per_person", "limit_per_accident", "limit_property_damage"):
            data[field] = getattr(row, field)
    sync_policy_collections_from_dict(policy, payload, collection_changes, normalize_vehicles=False)
