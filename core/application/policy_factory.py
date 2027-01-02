"""Policy object factory helpers for extraction and manual entry."""

from __future__ import annotations

import copy
import json
from typing import Any

import pandas as pd

from core.application.policy_normalization import (
    ACCOUNT_TYPE_BY_POLICY,
    adapt_extraction_coverages,
    build_extraction_extras_json,
    normalize_ingestion_dates,
    overlay_coi_summary_limits_into_policy,
    reconcile_flat_limits_into_coverages,
)
from core.application.policy_service_support import extract_field_confidences
from core.application.policy_update import UpdateMode, hydrate_scalars, hydrate_update
from core.collection_compare import normalize_driver_record
from core.coverage_persistence import append_coverage_from_dict, norm_vin
from core.database import AdditionalInterest, Coverage, Driver, Policy, Vehicle
from core.duplicate_detection import is_geico_zero_suffix_variant
from core.policy_limits import derive_coverage_flags
from core.premium_metadata import apply_extraction_premium_metadata
from policyextract._util.naic import NULLISH_NAIC_VALUES, normalize_naic
from utils.naic_utils import normalize_policy_naic_fields
from utils.vehicle_display import normalize_vehicle_record


def is_malformed_explicit_naic(value: Any) -> bool:
    """Return True when a non-empty explicit NAIC fails 5-digit validation."""
    if value is None:
        return False
    text = str(value).strip()
    if not text or text.upper() in NULLISH_NAIC_VALUES:
        return False
    return normalize_naic(text) is None


def _raw_explicit_naic(policy: dict[str, Any] | None) -> str:
    if not isinstance(policy, dict):
        return ""
    if "naic_number" in policy:
        raw = policy.get("naic_number")
        if raw is None and "naic" in policy:
            raw = policy.get("naic")
    else:
        raw = policy.get("naic")
    if raw is None:
        return ""
    return str(raw).strip()


def normalize_policy_data(
    extraction_result: dict,
    *,
    skip_nhtsa: bool = False,
    reconcile_limits: bool = True,
) -> dict:
    """Normalize extraction data; canonical writes may disable live VIN enrichment."""
    extraction_result = copy.deepcopy(extraction_result)
    policy_data = extraction_result.setdefault("policy", {})
    classification = extraction_result.get("classification", {})
    policy_type = classification.get("policy_type") or "unknown"

    account_type = ACCOUNT_TYPE_BY_POLICY.get(policy_type, "Commercial")
    policy_data["account_type"] = account_type

    policy_data["policy_type"] = policy_type
    policy_data["document_type"] = classification.get("document_type")
    policy_data["classification_confidence"] = classification.get("confidence")
    policy_data["classification_signals"] = json.dumps(classification.get("signals", []))
    policy_data["field_confidences"] = extract_field_confidences(policy_data)
    policy_data["premium_audit_flag"] = (
        (extraction_result.get("audits") or {}).get("premium", {}).get("flag")
    )
    apply_extraction_premium_metadata(policy_data)
    overlay_coi_summary_limits_into_policy(extraction_result)
    policy_data = extraction_result.get("policy", policy_data)
    raw_vehicles = extraction_result.get("vehicles", [])
    vehicles = []
    for row in raw_vehicles:
        if isinstance(row, Vehicle):
            # Pass-through existing ORM vehicles without re-normalizing,
            # preserving already-persisted display case for COI and other
            # canonical reads that echo the current projection.
            vehicles.append(
                {
                    "year": row.year,
                    "make": row.make,
                    "model": row.model,
                    "vin": row.vin,
                    "gvw": row.gvw,
                    "vehicle_type": row.vehicle_type,
                    "chassis": row.chassis,
                    "body": row.body,
                }
            )
        elif isinstance(row, dict) and (row.get("vin") or row.get("make")):
            vehicle = normalize_vehicle_record(row, skip_nhtsa=skip_nhtsa)
            if "vehicles" in extraction_result.get("_review_collections", ()):
                # Normalization must not restore fields explicitly cleared in Review.
                for key in ("gvw", "chassis", "body", "type"):
                    if key in row and row[key] is None:
                        vehicle[key] = None
                        if key == "type":
                            vehicle["vehicle_type"] = None
            vehicles.append(vehicle)
    raw_drivers = extraction_result.get("drivers", [])
    drivers = [
        normalize_driver_record(row)
        for row in raw_drivers
        if isinstance(row, dict) and row.get("full_name")
    ]
    normalized = {
        "policy": policy_data,
        "vehicles": vehicles,
        "coverages": extraction_result.get("coverages", []),
        "drivers": drivers,
        "additional_interests": extraction_result.get("additional_interests", []),
        "policy_data_source": extraction_result.get("policy_data_source"),
        "classification": classification,
    }
    if reconcile_limits:
        reconcile_flat_limits_into_coverages(normalized)
    from policyextract.model.from_payload import flatten_product_data_to_extensions

    extras_src = dict(extraction_result)
    extras_src["coverages"] = normalized["coverages"]
    extras_src["vehicles"] = vehicles
    extras_src["policy"] = normalized["policy"]
    flattened_ext = flatten_product_data_to_extensions(extraction_result.get("product_data"))
    explicit_ext = extraction_result.get("product_extensions")
    if isinstance(explicit_ext, dict):
        flattened_ext.update(copy.deepcopy(explicit_ext))
    if flattened_ext:
        extras_src["product_extensions"] = flattened_ext
    normalized["extraction_extras"] = build_extraction_extras_json(extras_src)
    return normalized


def prepare_extraction_candidate(
    extraction_result: dict,
    existing: Policy | None = None,
    *,
    update_mode: UpdateMode | None = None,
) -> dict:
    """One full replacement, shared by extraction preview and persistence."""
    from core.canonical_policy.adapters import content_to_policy_projection
    from policyextract.model.from_payload import (
        content_from_normalized_payload,
        flatten_product_data_to_extensions,
    )
    from policyextract.pipeline.canonical import assign_sole_vehicle

    source = copy.deepcopy(extraction_result)
    source_policy = source.setdefault("policy", {})
    raw_explicit_naic = _raw_explicit_naic(source_policy)
    has_malformed_explicit_naic = is_malformed_explicit_naic(raw_explicit_naic)
    normalize_ingestion_dates(source_policy)
    if existing is not None:
        if update_mode is not None:
            source["update_mode"] = update_mode
        hydrate_scalars(source, existing)
    adapt_extraction_coverages(source)
    assign_sole_vehicle(source.get("coverages"), source.get("vehicles"))
    normalized = normalize_policy_data(source, skip_nhtsa=True, reconcile_limits=False)
    merged_extensions = flatten_product_data_to_extensions(source.get("product_data"))
    explicit_extensions = source.get("product_extensions")
    if isinstance(explicit_extensions, dict):
        merged_extensions.update(copy.deepcopy(explicit_extensions))
    normalized["product_extensions"] = merged_extensions
    if existing is not None:
        hydrate_update(source, existing, normalized)
        adapt_extraction_coverages({**normalized, "_coverage_edits_resolved": True})
    # Raw extraction can omit the code or return null. An operator-cleared
    # review carries the submitted empty string until canonical projection.
    if source_policy.get("naic_number") is None:
        normalized["policy"]["naic_number"] = raw_explicit_naic
        normalize_policy_naic_fields(normalized["policy"])
    projection = content_to_policy_projection(content_from_normalized_payload(normalized))
    normalized["policy"].update(projection.pop("policy"))
    if has_malformed_explicit_naic:
        # Preserve malformed explicit NAIC so fresh validation flags INVALID_NAIC
        # instead of silently dropping it to NULL or substituting a carrier NAIC.
        normalized["policy"]["naic_number"] = raw_explicit_naic
    # Preserve the established policy-number display exception.
    policy_number = source["policy"].get("policy_number")
    if existing is not None and is_geico_zero_suffix_variant(
        policy_number,
        source["policy"].get("carrier_name"),
        existing.policy_number,
        existing.carrier_name,
    ):
        # The same GEICO policy printed with or without "-00": keep the stored
        # form so re-uploading the other form is not a policy-number change.
        policy_number = existing.policy_number
    normalized["policy"]["policy_number"] = policy_number
    normalized.update(projection)
    return normalized


def create_policy_from_dict(data: dict, *, canonical: bool = False) -> Policy:
    """
    Factory method to create a Policy object from a dictionary.
    Handles creating nested objects (Vehicles, Drivers, Coverages, AIs).

    Canonical projections are already normalized and must not trigger a second
    VIN/NHTSA enrichment pass, which could change the content being versioned.
    """
    effective_dt = pd.to_datetime(data.get("effective_date"), errors="coerce")
    expiration_dt = pd.to_datetime(data.get("expiration_date"), errors="coerce")

    status_val = data.get("status", "Active")
    policy_status_val = data.get("policy_status") or str(status_val).strip().lower()

    data = dict(data)
    if not canonical:
        normalize_policy_naic_fields(data)

    signals = data.get("classification_signals", [])
    if isinstance(signals, list):
        signals_json = json.dumps(signals)
    else:
        signals_json = signals

    extraction_extras = data.get("extraction_extras")
    product_extensions = data.get("product_extensions")
    if product_extensions:
        extras: dict[str, Any] = {}
        if extraction_extras:
            try:
                extras = json.loads(extraction_extras)
            except (json.JSONDecodeError, TypeError):
                extras = {}
        if not isinstance(extras, dict):
            extras = {}
        extras["product_extensions"] = product_extensions
        extraction_extras = json.dumps(extras, sort_keys=True)

    policy = Policy(
        carrier_name=data.get("carrier_name"),
        underwriter_name=data.get("underwriter_name"),
        naic_number=data.get("naic_number"),
        policy_number=data.get("policy_number"),
        effective_date=effective_dt.date() if pd.notnull(effective_dt) else None,
        expiration_date=expiration_dt.date() if pd.notnull(expiration_dt) else None,
        insured_name=data.get("insured_name"),
        business_name=data.get("business_name"),
        insured_address=data.get("insured_address"),
        insured_city=data.get("insured_city"),
        insured_state_code=data.get("insured_state_code"),
        insured_zip=data.get("insured_zip"),
        premium=data.get("premium"),
        premium_amount=data.get("premium_amount"),
        premium_currency=data.get("premium_currency"),
        premium_source=data.get("premium_source"),
        premium_synced_at=data.get("premium_synced_at"),
        premium_match_status=data.get("premium_match_status"),
        bitrix_deal_id=data.get("bitrix_deal_id"),
        bitrix_premium=data.get("bitrix_premium"),
        bitrix_premium_amount=data.get("bitrix_premium_amount"),
        bitrix_premium_currency=data.get("bitrix_premium_currency"),
        state=data.get("state"),
        financial_responsibility_name=data.get("financial_responsibility_name"),
        account_type=data.get("account_type"),
        document_type=data.get("document_type"),
        policy_data_source=data.get("policy_data_source"),
        field_confidences=data.get("field_confidences"),
        premium_audit_flag=data.get("premium_audit_flag"),
        policy_type=data.get("policy_type"),
        classification_confidence=data.get("classification_confidence"),
        classification_signals=signals_json,
        status=status_val,
        policy_status=policy_status_val,
        extraction_extras=extraction_extras,
    )

    for v in data.get("vehicles", []):
        if isinstance(v, dict):
            if not v.get("vin") and not v.get("make"):
                continue
            if not canonical:
                v = normalize_vehicle_record(v)
            policy.vehicles.append(
                Vehicle(
                    year=v.get("year"),
                    make=v.get("make"),
                    model=v.get("model"),
                    vin=v.get("vin"),
                    gvw=v.get("gvw"),
                    vehicle_type=v.get("vehicle_type") or v.get("type"),
                    chassis=v.get("chassis"),
                    body=v.get("body"),
                )
            )
        elif isinstance(v, Vehicle):
            policy.vehicles.append(v)

    for d in data.get("drivers", []):
        if isinstance(d, dict):
            if not d.get("full_name"):
                continue
            policy.drivers.append(
                Driver(
                    full_name=d.get("full_name"),
                    license_number=d.get("license_number"),
                    is_excluded=d.get("is_excluded", False),
                )
            )
        elif isinstance(d, Driver):
            policy.drivers.append(d)

    vin_to_vehicle = {}
    for veh in policy.vehicles:
        nv = norm_vin(getattr(veh, "vin", None))
        if nv:
            vin_to_vehicle[nv] = veh

    if not canonical and not data.get("coverages"):
        # Circular import: modules.extraction.__init__ pulls pipeline which pulls services.
        from policyextract.pipeline.coverage_backfill import synthesize_missing_coverages

        synth = synthesize_missing_coverages(
            existing=[],
            flat=data,
            policy_type=data.get("policy_type"),
        )
        if synth:
            for entry in synth:
                entry.pop("_backfill_source", None)
            data["coverages"] = synth

    for c in data.get("coverages", []):
        if isinstance(c, dict):
            append_coverage_from_dict(policy, c, vin_to_vehicle)
        elif isinstance(c, Coverage):
            policy.coverages.append(c)

    derive_coverage_flags(policy)

    for a in data.get("additional_interests", []):
        if isinstance(a, dict):
            if not a.get("name"):
                continue
            policy.additional_interests.append(
                AdditionalInterest(
                    name=a.get("name"),
                    address=a.get("address"),
                    interest_type=a.get("interest_type"),
                )
            )
        elif isinstance(a, AdditionalInterest):
            policy.additional_interests.append(a)

    return policy


def create_policy_instance(extraction_result: dict) -> Policy:
    """Create a transient Policy object from extraction data."""
    normalized = normalize_policy_data(extraction_result)

    flat_data = normalized["policy"].copy()
    flat_data["vehicles"] = normalized["vehicles"]
    flat_data["coverages"] = normalized["coverages"]
    flat_data["drivers"] = normalized["drivers"]
    flat_data["additional_interests"] = normalized["additional_interests"]
    if normalized.get("policy_data_source"):
        flat_data["policy_data_source"] = normalized["policy_data_source"]
    if normalized.get("extraction_extras"):
        flat_data["extraction_extras"] = normalized["extraction_extras"]

    return create_policy_from_dict(flat_data)
