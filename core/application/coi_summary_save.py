"""COI summary extraction payload assembly for policy persistence."""

from __future__ import annotations

import copy
from typing import Any

from core.application.errors import ApplicationValidationError, FieldError
from core.application.policy_service_support import (
    clean_limit_text,
    clean_text,
    merge_coi_policy_rows,
)
from core.policy_limits import COI_ROW_FLAT_LIMIT_KEYS
from policyextract.ontology.limits import has_general_liability_from_flat
from policyextract.pipeline.policy_types import is_unset_policy_type


def flatten_reviewed_coi_summary(payload: dict[str, Any]) -> dict[str, Any]:
    """Save the operator-reviewed policy, not the raw multi-row COI summary."""
    summary = payload.get("coi_summary")
    has_summary_rows = isinstance(summary, dict) and bool(summary.get("policies"))
    if not has_summary_rows:
        return payload
    if len(group_coi_summary_policies(summary)) > 1:
        raise ApplicationValidationError(
            "This document contains multiple policies. Upload a separate document for each policy."
        )
    flattened = dict(payload)
    flattened.pop("coi_summary", None)
    classification = flattened.get("classification")
    document_type = None
    if isinstance(classification, dict):
        document_type = classification.get("document_type")
    flattened["policy_data_source"] = (
        document_type or flattened.get("document_type") or "certificate_of_insurance"
    )
    return flattened


def group_coi_summary_policies(summary: dict) -> dict[str, list[dict]]:
    policies = summary.get("policies") or []
    grouped: dict[str, list[dict]] = {}
    for row in policies:
        if not isinstance(row, dict):
            continue
        policy_number = clean_text(row.get("policy_number"))
        if not policy_number:
            continue
        grouped.setdefault(policy_number, []).append(row)
    return grouped


def build_coi_summary_extraction_payload(
    policy_number: str,
    rows: list[dict],
    summary: dict,
    extraction_result: dict,
) -> dict:
    _validate_coi_policy_rows(rows)
    merged_row = merge_coi_policy_rows(rows)
    limits = merged_row.get("limits") if isinstance(merged_row.get("limits"), dict) else {}
    flat_limits = {key: clean_limit_text(limits.get(key)) for key in COI_ROW_FLAT_LIMIT_KEYS}
    insured_summary = summary.get("insured") if isinstance(summary.get("insured"), dict) else {}
    policy_type = (extraction_result.get("classification") or {}).get("policy_type")
    if is_unset_policy_type(policy_type):
        policy_type = merged_row.get("policy_type") or "unknown"

    policy_payload = {
        **copy.deepcopy(extraction_result),
        "classification": {
            **(extraction_result.get("classification") or {}),
            "policy_type": policy_type,
        },
        "policy": {
            "carrier_name": merged_row.get("carrier_name"),
            "underwriter_name": merged_row.get("underwriter_name"),
            "carrier_name_confidence": merged_row.get("carrier_name_confidence"),
            "naic_number": merged_row.get("naic_number"),
            "policy_number": policy_number,
            "policy_number_confidence": merged_row.get("policy_number_confidence"),
            "effective_date": merged_row.get("effective_date"),
            "effective_date_confidence": merged_row.get("effective_date_confidence"),
            "expiration_date": merged_row.get("expiration_date"),
            "expiration_date_confidence": merged_row.get("expiration_date_confidence"),
            "insured_name": clean_text(merged_row.get("insured_name"))
            or clean_text(insured_summary.get("name")),
            "insured_name_confidence": merged_row.get("insured_name_confidence"),
            "insured_address": clean_text(insured_summary.get("address")),
            "insured_city": clean_text(insured_summary.get("city")),
            "insured_state_code": clean_text(
                insured_summary.get("state_code") or insured_summary.get("state")
            ),
            "insured_zip": clean_text(insured_summary.get("zip")),
            "premium": clean_text(merged_row.get("premium")),
            "premium_confidence": merged_row.get("premium_confidence"),
            "financial_responsibility_name": clean_text(
                (summary.get("producer") or {}).get("name")
            ),
            **flat_limits,
            "liability_limit_confidence": clean_text(limits.get("liability_limit_confidence")),
            "cargo_limit_confidence": clean_text(limits.get("cargo_limit_confidence")),
            "has_general_liability": (
                has_general_liability_from_flat(flat_limits)
                or "general" in str(merged_row.get("policy_type") or "").lower()
            ),
            "has_auto_liability": bool(
                flat_limits["liability_limit"]
                or "auto" in str(merged_row.get("policy_type") or "").lower()
            ),
            "document_type": extraction_result.get("classification", {}).get("document_type"),
            "classification_confidence": extraction_result.get("classification", {}).get(
                "confidence"
            ),
            "classification_signals": extraction_result.get("classification", {}).get(
                "signals", []
            ),
        },
        "vehicles": copy.deepcopy(extraction_result.get("vehicles", [])),
        "drivers": copy.deepcopy(extraction_result.get("drivers", [])),
        "coverages": copy.deepcopy(extraction_result.get("coverages", [])),
        "additional_interests": copy.deepcopy(extraction_result.get("additional_interests", [])),
        "policy_data_source": "coi_summary",
        "compliance": extraction_result.get("compliance") or {},
        "coi_summary": {**summary, "merged_row_count": len(rows)},
    }
    policy_payload["policy"]["policy_type"] = policy_payload["classification"]["policy_type"]
    return policy_payload


def _validate_coi_policy_rows(rows: list[dict]) -> None:
    from core.application.policy_normalization import normalize_ingestion_dates
    from policyextract.ontology.normalization import parse_ingestion_amount

    seen = {}
    for row in rows:
        # COI row types describe coverages (e.g. auto liability and cargo),
        # which may legitimately share one policy number.
        facts = {
            name: row.get(name)
            for name in (
                "carrier_name",
                "underwriter_name",
                "naic_number",
                "insured_name",
                "effective_date",
                "expiration_date",
            )
        }
        try:
            normalize_ingestion_dates(facts)
        except ApplicationValidationError:
            # A single malformed date is editable; contradictory rows are not.
            pass
        facts.update(
            {
                f"limits.{name}": value
                for name, value in (row.get("limits") or {}).items()
                if name in COI_ROW_FLAT_LIMIT_KEYS
            }
        )
        for name, value in facts.items():
            if value is None or str(value).strip() == "":
                continue
            normalized = str(value).strip().casefold()
            if name.startswith("limits."):
                try:
                    normalized = str(parse_ingestion_amount(value))
                except ValueError:
                    pass
            if name in seen and seen[name] != normalized:
                raise ApplicationValidationError(
                    "The selected certificate policy has conflicting source facts. Correct the source document before saving.",
                    field_errors=[
                        FieldError("policy_number", "Conflicting policy rows cannot be combined.")
                    ],
                )
            seen[name] = normalized


def prepare_single_policy_extraction(payload: dict) -> dict:
    """Resolve source attribution before review edits; never mix policy groups."""
    summary = payload.get("coi_summary")
    if not isinstance(summary, dict) or not summary.get("policies"):
        return copy.deepcopy(payload)
    groups = group_coi_summary_policies(summary)
    if len(groups) > 1:
        raise ApplicationValidationError(
            "This document contains multiple policies. Upload a separate document for each policy."
        )
    if not groups:
        raise ApplicationValidationError("No policy number was extracted from this certificate.")
    key, rows = next(iter(groups.items()))
    selected = build_coi_summary_extraction_payload(key, rows, summary, payload)
    selected.pop("coi_summary", None)
    selected["policy_data_source"] = (selected.get("classification") or {}).get(
        "document_type"
    ) or "certificate_of_insurance"
    return selected
