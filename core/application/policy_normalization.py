"""Shared policy normalization helpers and extraction constants."""

from __future__ import annotations

import json
import re
from datetime import date, datetime

from core.application.errors import ApplicationValidationError, FieldError
from core.canonical_policy import _canonical_value
from core.policy_limits import overlay_coi_policy_row
from policyextract.ontology.limits import (
    COVERAGE_FLAG_POLICY_KEYS,
    FLAT_LIMIT_POLICY_KEYS,
    derive_legacy_gl_flat_fields,
)
from policyextract.ontology.normalization import parse_ingestion_amount
from policyextract.pipeline.coverage_backfill import apply_flat_limit_edits


def normalize_ingestion_dates(policy: dict) -> None:
    for key in ("effective_date", "expiration_date"):
        value = policy.get(key)
        if value is None or (isinstance(value, str) and not value.strip()):
            policy[key] = None
            continue
        parsed = (
            value.date()
            if isinstance(value, datetime)
            else value
            if isinstance(value, date)
            else None
        )
        if parsed is None and isinstance(value, str):
            for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m-%d-%Y", "%Y/%m/%d", "%m/%d/%y"):
                try:
                    parsed = datetime.strptime(value.strip(), fmt).date()
                    break
                except ValueError:
                    pass
            if parsed is None:
                try:
                    parsed = datetime.fromisoformat(value.strip()).date()
                except ValueError:
                    pass
        if parsed is None:
            raise ApplicationValidationError(
                "Correct the policy date.", field_errors=[FieldError(key, "Enter a valid date.")]
            )
        policy[key] = parsed.isoformat()


def adapt_extraction_coverages(payload: dict) -> None:
    """Adapt a private extraction copy; never backfill an explicit replacement."""
    from policyextract.ontology.limits import derive_policy_limit_display

    # Flat limits may synthesize a few coverage rows. They do not establish
    # that the document supplied the full schedule.
    payload.setdefault("_coverage_schedule_omitted", not payload.get("coverages"))
    validate_ingestion_amounts(payload)
    if not payload.get("coverages") and not payload.get("_coverage_edits_resolved"):
        reconcile_flat_limits_into_coverages(payload)
    payload["_coverage_edits_resolved"] = True
    policy = payload.setdefault("policy", {})
    for key in FLAT_LIMIT_POLICY_KEYS:
        policy.pop(key, None)
    policy.update(derive_policy_limit_display(payload.get("coverages") or []))


def normalize_flat_amount(key: str, value):
    """Normalize one editable summary using the live monetary input contract."""
    if value is None or str(value).strip().casefold() in {
        "",
        "included",
        "exists",
        "statutory",
        "unlimited",
        "n/a",
        "none",
        "null",
        "-",
    }:
        return value
    try:
        text = re.sub(r"\s+(?:CSL|Occ(?:urrence)?)$", "", str(value).strip(), flags=re.IGNORECASE)
        if key == "cargo_limit":
            text = re.sub(r"\s+Cargo\s+w\s*/$", "", text, flags=re.IGNORECASE)
        if key.endswith("deductible"):
            text = re.sub(r"\s+Deductible$", "", text, flags=re.IGNORECASE)
        parts = text.split("/")
        permitted_parts = (
            {1, 2, 3}
            if key in {"liability_limit", "um_uim_limit"}
            else {1, 2}
            if key in {"general_liability_limit", "gl_occurrence_limit"}
            else {1}
        )
        if len(parts) not in permitted_parts:
            raise ValueError("Enter one amount, or a supported liability split limit.")
        amounts = [parse_ingestion_amount(part.strip()) for part in parts]
        if any(amount is None for amount in amounts):
            raise ValueError("Enter complete monetary amounts.")
        return "/".join(str(amount) for amount in amounts)
    except ValueError as exc:
        raise ApplicationValidationError(
            "Correct the coverage amounts.", field_errors=[FieldError(key, str(exc))]
        ) from exc


def validate_ingestion_amounts(payload: dict) -> None:
    """Validate and coerce a private new-input copy, leaving history untouched."""
    errors = []
    for index, row in enumerate(payload.get("coverages") or []):
        if not isinstance(row, dict):
            raise ApplicationValidationError("Coverage rows must be objects.")
        limits = row.get("limits") or {}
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
            for container in (row, limits):
                if key not in container:
                    continue
                try:
                    container[key] = parse_ingestion_amount(container[key])
                except ValueError as exc:
                    errors.append(FieldError(f"coverages.{index}.{key}", str(exc)))
    # Structured rows make the flat summaries display-only.
    if not payload.get("coverages") and not payload.get("_coverage_edits_resolved"):
        policy = payload.get("policy") or {}
        cargo = re.fullmatch(
            r"(.+?)\s+Cargo\s+w\s*/\s*(.+?)\s+Deductible",
            str(policy.get("cargo_limit") or ""),
            re.IGNORECASE,
        )
        if cargo:
            try:
                limit = normalize_flat_amount("cargo_limit", cargo[1])
                deductible = normalize_flat_amount("cargo_deductible", cargo[2])
                supplied = normalize_flat_amount("cargo_deductible", policy.get("cargo_deductible"))
                if supplied not in (None, "", deductible):
                    raise ApplicationValidationError(
                        "Conflicting cargo deductibles.",
                        field_errors=[
                            FieldError(
                                "cargo_deductible", "The cargo limit text and deductible disagree."
                            )
                        ],
                    )
                policy.update(cargo_limit=limit, cargo_deductible=deductible)
            except ApplicationValidationError as exc:
                errors.extend(exc.field_errors)
        for key in FLAT_LIMIT_POLICY_KEYS:
            if key in policy:
                try:
                    policy[key] = normalize_flat_amount(key, policy[key])
                except ApplicationValidationError as exc:
                    errors.extend(exc.field_errors)
    if errors:
        raise ApplicationValidationError("Correct the coverage amounts.", field_errors=errors)


def requires_review_correction(finding) -> bool:
    """An unassigned row can stay in a draft but cannot become a policy fact."""
    return finding.severity == "ERROR" or finding.code in {
        "VEHICLE_ASSIGNMENT_REQUIRED",
        "DUPLICATE_VIN",
    }


def validate_extraction_candidate(candidate: dict, *, raise_on_error: bool = True):
    """Enforce final extraction invariants, with no provider or database calls."""
    import copy

    from policyextract.ontology.limits import coverage_to_dict
    from policyextract.ontology.normalization import enrich_coverage_from_registry
    from policyextract.products.product_profiles import get_product_profile
    from policyextract.validation import ValidationFinding, ValidationResult

    policy = candidate["policy"]
    findings = []
    effective, expiration = policy.get("effective_date"), policy.get("expiration_date")
    if effective and expiration and effective >= expiration:
        findings.append(
            ValidationFinding(
                "ERROR",
                "INVALID_DATE_RANGE",
                "policy.effective_date",
                None,
                "Effective date must precede expiration date.",
            )
        )
    view = copy.deepcopy(candidate)
    view["coverages"] = []
    for row in candidate.get("coverages") or []:
        row = enrich_coverage_from_registry(coverage_to_dict(row))
        view["coverages"].append(row)
    profile = get_product_profile(policy.get("policy_type"), policy.get("document_type"))
    if profile is not None:
        findings.extend(profile.validate_result(view).findings)
    elif fallback := get_product_profile(policy.get("policy_type")):
        # Legacy document labels can predate today's routing taxonomy. They
        # still need a valid vehicle assignment before a coverage can be saved.
        findings.extend(
            item
            for item in fallback.validate_result(view).findings
            if item.code
            in {"VEHICLE_ASSIGNMENT_REQUIRED", "BROKEN_VEHICLE_REFERENCE", "DUPLICATE_VIN"}
        )
    result = ValidationResult(tuple(findings))
    errors = [
        FieldError(item.field_path.removeprefix("policy."), item.message, item.code)
        for item in result.findings
        if requires_review_correction(item)
    ]
    if errors and raise_on_error:
        raise ApplicationValidationError(
            "Correct the extraction before saving.", field_errors=errors
        )
    return result if profile is not None or findings else None


ACCOUNT_TYPE_BY_POLICY = {
    "personal_auto": "Personal",
    "commercial_auto": "Commercial",
    "general_liability": "Commercial",
    "bop": "Commercial",
    "commercial_package": "Commercial",
    "umbrella": "Commercial",
    "motor_truck_cargo": "Commercial",
    "unknown": "Commercial",
}


def format_policy_type_label(value: str | None) -> str:
    raw = str(value or "").strip()
    if not raw:
        return "Unclassified"
    return raw.replace("_", " ").title()


EXISTING_POLICY_STATUSES = frozenset(
    {
        "exact_policy_match",
        "exact_number_carrier_conflict",
    }
)


def overlay_coi_summary_limits_into_policy(extraction_result: dict) -> None:
    """Merge matched coi_summary row limits into policy before reconcile."""
    if extraction_result.get("policy_data_source") != "coi_summary":
        return
    summary = extraction_result.get("coi_summary") or {}
    policies = [row for row in (summary.get("policies") or []) if isinstance(row, dict)]
    if not policies:
        return
    policy = extraction_result.setdefault("policy", {})
    policy_number = str(policy.get("policy_number") or "").strip()
    selected = None
    if policy_number:
        matches = [
            row for row in policies if str(row.get("policy_number") or "").strip() == policy_number
        ]
        if len(matches) == 1:
            selected = matches[0]
    if selected is None and len(policies) == 1:
        selected = policies[0]
    if selected is None:
        return
    extraction_result["policy"] = overlay_coi_policy_row(policy, selected)


def reconcile_flat_limits_into_coverages(extraction_result: dict) -> None:
    """Merge editable flat limit fields into coverages[]; strip non-authoritative flags."""
    policy = extraction_result.setdefault("policy", {})
    derive_legacy_gl_flat_fields(policy)
    classification = extraction_result.get("classification") or {}
    flat = {key: policy.get(key) for key in FLAT_LIMIT_POLICY_KEYS}
    policy_type = policy.get("policy_type") or classification.get("policy_type")
    flat["policy_type"] = policy_type
    extraction_result["coverages"] = apply_flat_limit_edits(
        extraction_result.get("coverages") or [],
        flat,
        policy_type,
    )
    for key in COVERAGE_FLAG_POLICY_KEYS:
        policy.pop(key, None)


def build_extraction_extras_json(extraction_result: dict) -> str | None:
    """JSON blob for compliance and ontology fields not stored in relational columns."""
    comp = dict(extraction_result.get("compliance") or {})
    policy_data_source = extraction_result.get("policy_data_source")
    pol = extraction_result.get("policy") or {}
    coverages = extraction_result.get("coverages") or []
    vehicles = extraction_result.get("vehicles") or []
    audits = extraction_result.get("audits") or {}
    raw_audit = extraction_result.get("extraction_audit") or {}
    extraction_audit = {
        k: raw_audit[k]
        for k in (
            "backfilled_coverages",
            "rejected_coverages",
            "liability_normalization",
            "coverage_signal_audit",
            "coverage_text_candidates",
            "general_liability_text_limits",
            "memo_cargo_reefer",
            "memo_physical_damage",
            "classification_warnings",
            "ontology_notes",
            "commercial_flags",
        )
        if raw_audit.get(k)
    }
    pol_ont = {
        k: pol.get(k)
        for k in (
            "um_stacked_effective_limit",
            "statutory_auto_liability_display",
            "statutory_auto_liability_resolved",
        )
        if pol.get(k) is not None
    }
    veh_ont = [
        {
            "vin": v.get("vin"),
            "covered_auto_symbols": v.get("covered_auto_symbols"),
            "radius_of_operation": v.get("radius_of_operation"),
            "business_use_class": v.get("business_use_class"),
        }
        for v in vehicles
    ]
    cov_ont = [
        {
            "coverage_code": c.get("coverage_code"),
            "vehicle_vin": c.get("vehicle_vin"),
            "hnoa_basis": c.get("hnoa_basis"),
            "hnoa_attached_to": c.get("hnoa_attached_to"),
            "limit_descriptor": c.get("limit_descriptor"),
        }
        for c in coverages
    ]

    def _row_has_values(d: dict) -> bool:
        return any(v not in (None, "", [], {}) for v in d.values())

    product_extensions = extraction_result.get("product_extensions")
    product_extensions_payload = None
    if product_extensions:
        product_extensions_payload = _canonical_value(dict(product_extensions))
    has_content = (
        bool(comp)
        or bool(pol_ont)
        or bool(policy_data_source)
        or bool(audits)
        or bool(extraction_audit)
        or any(_row_has_values(d) for d in veh_ont)
        or any(_row_has_values(d) for d in cov_ont)
        or bool(product_extensions_payload)
    )
    if not has_content:
        return None
    payload = {
        "policy_data_source": policy_data_source,
        "compliance": comp,
        "audits": audits,
        "extraction_audit": extraction_audit,
        "policy_ontology": pol_ont,
        "vehicles_ontology": veh_ont,
        "coverages_ontology": cov_ont,
    }
    if product_extensions_payload:
        payload["product_extensions"] = product_extensions_payload
    return json.dumps(payload, sort_keys=True, default=str)
