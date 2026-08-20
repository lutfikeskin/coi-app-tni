"""COI summary extraction payload assembly for policy persistence."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from core.application.policy_service_support import clean_limit_text, clean_text, merge_coi_policy_rows
from core.policy_limits import has_general_liability_from_flat
from modules.extraction.coverage_backfill import synthesize_missing_coverages


@dataclass(frozen=True)
class CoiSummaryGroupResult:
    grouped: dict[str, list[dict]]
    skipped_count: int


def flatten_reviewed_coi_summary(payload: dict[str, Any]) -> dict[str, Any]:
    """Save the operator-reviewed policy, not the raw multi-row COI summary."""
    summary = payload.get("coi_summary")
    has_summary_rows = isinstance(summary, dict) and bool(summary.get("policies"))
    if payload.get("policy_data_source") != "coi_summary" and not has_summary_rows:
        return payload
    if not has_summary_rows:
        return payload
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


def group_coi_summary_policies(summary: dict) -> CoiSummaryGroupResult:
    policies = summary.get("policies") or []
    grouped: dict[str, list[dict]] = {}
    skipped_count = 0
    for row in policies:
        if not isinstance(row, dict):
            skipped_count += 1
            continue
        policy_number = clean_text(row.get("policy_number"))
        if not policy_number:
            skipped_count += 1
            continue
        grouped.setdefault(policy_number, []).append(row)
    return CoiSummaryGroupResult(grouped=grouped, skipped_count=skipped_count)


def build_coi_summary_extraction_payload(
    policy_number: str,
    rows: list[dict],
    summary: dict,
    extraction_result: dict,
) -> dict:
    merged_row = merge_coi_policy_rows(rows)
    limits = merged_row.get("limits") if isinstance(merged_row.get("limits"), dict) else {}
    insured_summary = summary.get("insured") if isinstance(summary.get("insured"), dict) else {}

    policy_payload = {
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
            "insured_name": clean_text(merged_row.get("insured_name")) or clean_text(insured_summary.get("name")),
            "insured_name_confidence": merged_row.get("insured_name_confidence"),
            "insured_address": clean_text(insured_summary.get("address")),
            "insured_city": clean_text(insured_summary.get("city")),
            "insured_state_code": clean_text(insured_summary.get("state_code") or insured_summary.get("state")),
            "insured_zip": clean_text(insured_summary.get("zip")),
            "premium": clean_text(merged_row.get("premium")),
            "premium_confidence": merged_row.get("premium_confidence"),
            "financial_responsibility_name": clean_text((summary.get("producer") or {}).get("name")),
            "liability_limit": clean_limit_text(limits.get("liability_limit")),
            "liability_limit_confidence": clean_text(limits.get("liability_limit_confidence")),
            "general_liability_limit": clean_limit_text(limits.get("general_liability_limit")),
            "gl_occurrence_limit": clean_limit_text(limits.get("gl_occurrence_limit")),
            "gl_general_aggregate": clean_limit_text(limits.get("gl_general_aggregate")),
            "gl_products_completed_operations_aggregate": clean_limit_text(
                limits.get("gl_products_completed_operations_aggregate")
            ),
            "cargo_limit": clean_limit_text(limits.get("cargo_limit")),
            "cargo_limit_confidence": clean_text(limits.get("cargo_limit_confidence")),
            "cargo_deductible": clean_limit_text(limits.get("cargo_deductible")),
            "reefer_limit": clean_limit_text(limits.get("reefer_limit")),
            "reefer_deductible": clean_limit_text(limits.get("reefer_deductible")),
            "um_uim_limit": clean_limit_text(limits.get("um_uim_limit")),
            "med_pay_limit": clean_limit_text(limits.get("med_pay_limit")),
            "pip_limit": clean_limit_text(limits.get("pip_limit")),
            "comp_deductible": clean_limit_text(limits.get("comp_deductible")),
            "coll_deductible": clean_limit_text(limits.get("coll_deductible")),
            "policy_type": merged_row.get("policy_type")
            or extraction_result.get("classification", {}).get("policy_type")
            or "unknown",
            "has_general_liability": (
                has_general_liability_from_flat({
                    "general_liability_limit": clean_limit_text(limits.get("general_liability_limit")),
                    "gl_occurrence_limit": clean_limit_text(limits.get("gl_occurrence_limit")),
                    "gl_general_aggregate": clean_limit_text(limits.get("gl_general_aggregate")),
                    "gl_products_completed_operations_aggregate": clean_limit_text(
                        limits.get("gl_products_completed_operations_aggregate")
                    ),
                })
                or "general" in str(merged_row.get("policy_type") or "").lower()
            ),
            "has_auto_liability": bool(
                clean_limit_text(limits.get("liability_limit"))
                or "auto" in str(merged_row.get("policy_type") or "").lower()
            ),
            "document_type": extraction_result.get("classification", {}).get("document_type"),
            "classification_confidence": extraction_result.get("classification", {}).get("confidence"),
            "classification_signals": extraction_result.get("classification", {}).get("signals", []),
        },
        "vehicles": extraction_result.get("vehicles", []),
        "drivers": extraction_result.get("drivers", []),
        "coverages": extraction_result.get("coverages", []),
        "additional_interests": extraction_result.get("additional_interests", []),
        "policy_data_source": "coi_summary",
        "compliance": extraction_result.get("compliance") or {},
        "coi_summary": {**summary, "merged_row_count": len(rows)},
    }

    synth = synthesize_missing_coverages(
        existing=policy_payload.get("coverages", []) or [],
        flat=policy_payload["policy"],
        policy_type=policy_payload["policy"].get("policy_type"),
    )
    if synth:
        covs_list = list(policy_payload.get("coverages") or [])
        audit_entries = []
        for entry in synth:
            src = entry.pop("_backfill_source", None)
            covs_list.append(entry)
            audit_entries.append({
                "coverage_code": entry.get("coverage_code"),
                "source": src,
            })
        policy_payload["coverages"] = covs_list
        policy_payload["extraction_audit"] = {"backfilled_coverages": audit_entries}

    return policy_payload
