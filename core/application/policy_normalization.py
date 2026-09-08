"""Shared policy normalization helpers and extraction constants."""

from __future__ import annotations

import json

from core.policy_limits import (
    COVERAGE_FLAG_POLICY_KEYS,
    FLAT_LIMIT_POLICY_KEYS,
    derive_legacy_gl_flat_fields,
    overlay_coi_policy_row,
)
from modules.extraction.coverage_backfill import apply_flat_limit_edits
from core.canonical_policy import _canonical_value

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

DEFAULT_STORED_POLICY_TYPE = "commercial_auto"
_UNSET_POLICY_TYPE_TOKENS = frozenset({"", "unknown"})


def is_unset_policy_type(value: str | None) -> bool:
    return str(value or "").strip().lower() in _UNSET_POLICY_TYPE_TOKENS


def coerce_stored_policy_type(value: str | None) -> str:
    """Persist a real product type; TNI's book defaults unset/unknown to commercial auto."""
    raw = str(value or "").strip()
    if is_unset_policy_type(raw):
        return DEFAULT_STORED_POLICY_TYPE
    return raw


def format_policy_type_label(value: str | None) -> str:
    return coerce_stored_policy_type(value).replace("_", " ").title()

EXISTING_POLICY_STATUSES = frozenset({
    "exact_policy_match",
    "exact_number_carrier_conflict",
})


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
            row
            for row in policies
            if str(row.get("policy_number") or "").strip() == policy_number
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


SQL_SCHEMA_CONTEXT = """
You are a SQLite expert. Convert the user question into a valid SQL query.

Database Schema:
Table 'policies':
  - id (int)
  - carrier_name (text)
  - policy_number (text)
  - effective_date (date YYYY-MM-DD)
  - expiration_date (date YYYY-MM-DD)
  - liability_limit (text, e.g. '$1,000,000')
  - general_liability_limit (text, e.g. '$1,000,000 Occ')
  - insured_name (text)
  - premium (text)
  - has_full_collision (bool)
  - policy_type (text, e.g. 'personal_auto', 'commercial_auto', 'general_liability')
  - account_type (text, e.g. 'Personal', 'Commercial')
  - has_auto_liability (bool)
  - has_general_liability (bool)

Table 'vehicles':
  - policy_id (fk to policies.id)
  - year (int)
  - make (text)
  - model (text)
  - vin (text)
  - gvw (int)
  - vehicle_type (text, e.g. 'Straight Truck', 'Tractor', 'Cargo Van')
  - chassis (text, e.g. 'Cab Chassis', 'Pickup')
  - body (text, e.g. 'Box', 'Dump')

Table 'drivers':
  - policy_id (fk to policies.id)
  - full_name (text)
  - license_number (text)
  - is_excluded (bool)

Table 'coverages':
  - policy_id (fk to policies.id)
  - coverage_code (text, e.g. 'AUTO_LIAB_BI', 'GL_OCCURRENCE')
  - family (text, e.g. 'auto_liability', 'general_liability')
  - per_person (int)
  - per_accident (int)
  - per_occurrence (int)
  - combined_single_limit (int)
  - aggregate (int)
  - deductible (int)
  - type (text, display name)

Rules:
1. Return ONLY the raw SQL query. No markdown, no explanations.
2. DO NOT include semicolons (;) at the end of the query.
3. Use LIKE for text searching (case insensitive).
4. Handle currency strings in 'liability_limit' or 'premium' by stripping '$' and ',' if mathematical comparison is needed (e.g. CAST(REPLACE(REPLACE(premium, '$', ''), ',', '') AS FLOAT)).
5. If asking for specific coverages like "Comp/Coll", check 'has_full_collision' or join with coverages table if needed (but currently simplified to boolean flags on policy).
""".strip()
