"""Post-parse extraction response normalization and context population."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from policyextract._logging import logger

from .extraction_response import (
    normalize_coi_result,
    normalize_endorsement_result,
)
from .extraction_types import ExtractionContext
from .policy_types import is_unset_policy_type

_FULL_POLICY_DICT_SECTIONS = ("classification", "policy")
_FULL_POLICY_LIST_SECTIONS = ("coverages", "vehicles", "drivers")


def _append_unique(target: list[str], flag: str) -> None:
    if flag and flag not in target:
        target.append(flag)


def inspect_raw_payload_structure(
    raw_data: Any, extraction_goal: str
) -> tuple[list[str], list[dict[str, Any]]]:
    """Run a lightweight, privacy-safe schema sanity check on the parsed LLM JSON.

    Returns ``(quality_flags, malformed_rows)``. Never echoes document values or PII.
    """
    flags: list[str] = []
    malformed_rows: list[dict[str, Any]] = []
    if not isinstance(raw_data, Mapping):
        _append_unique(flags, "invalid_payload_root")
        return flags, malformed_rows

    if extraction_goal == "coi_summary":
        policies = raw_data.get("policies")
        if policies is None:
            _append_unique(flags, "missing_section:policies")
        elif not isinstance(policies, list):
            _append_unique(flags, "invalid_section_type:policies")
            malformed_rows.append(
                {
                    "section": "coi_summary.policies",
                    "index": 0,
                    "reason": "invalid_section_type",
                }
            )
        elif len(policies) > 1:
            _append_unique(flags, "multiple_policies")

        insured = raw_data.get("insured")
        if insured is None:
            _append_unique(flags, "missing_section:insured")
        elif not isinstance(insured, Mapping):
            _append_unique(flags, "invalid_section_type:insured")
        return flags, malformed_rows

    if extraction_goal == "endorsement_summary":
        endorsement = raw_data.get("endorsement")
        if endorsement is not None and not isinstance(endorsement, Mapping):
            _append_unique(flags, "invalid_section_type:endorsement")
        elif endorsement is None and not raw_data.get("parent_policy_number"):
            _append_unique(flags, "missing_section:parent_policy_number")
        return flags, malformed_rows

    for key in _FULL_POLICY_DICT_SECTIONS:
        value = raw_data.get(key)
        if value is None:
            _append_unique(flags, f"missing_section:{key}")
        elif not isinstance(value, Mapping):
            _append_unique(flags, f"invalid_section_type:{key}")

    compliance = raw_data.get("compliance")
    if compliance is not None and not isinstance(compliance, Mapping):
        _append_unique(flags, "invalid_section_type:compliance")

    for key in _FULL_POLICY_LIST_SECTIONS:
        value = raw_data.get(key)
        if value is None:
            _append_unique(flags, f"missing_section:{key}")
        elif not isinstance(value, list):
            _append_unique(flags, f"invalid_section_type:{key}")
            malformed_rows.append(
                {
                    "section": key,
                    "index": 0,
                    "reason": "invalid_section_type",
                }
            )

    extra_policies = raw_data.get("policies")
    if (
        (isinstance(extra_policies, list) and len(extra_policies) > 1)
        or raw_data.get("secondary_policy")
        or raw_data.get("additional_policies")
    ):
        _append_unique(flags, "multiple_policies")

    return flags, malformed_rows


def _resolve_profile(ctx: ExtractionContext, profile: Any):
    if profile is not None:
        return profile
    from policyextract.products.product_profiles import get_product_profile

    policy_type = ctx.classification.get("policy_type")
    document_type = ctx.classification.get("document_type")
    resolved = get_product_profile(policy_type, document_type)
    if resolved is None and policy_type:
        resolved = get_product_profile(policy_type)
    return resolved


def apply_parsed_extraction(
    raw_data: dict,
    ctx: ExtractionContext,
    extraction_goal: str,
    *,
    user_policy_type: str | None = None,
    user_document_type: str | None = None,
    profile: Any = None,
) -> str | None:
    """
    Normalize parsed LLM payload into ctx and merge classification.

    Returns an early-exit error message, or None when processing should continue.
    """
    schema_flags, malformed_rows = inspect_raw_payload_structure(raw_data, extraction_goal)
    if schema_flags:
        existing_flags = list(ctx.usage_metadata.get("schema_quality_flags") or [])
        for flag in schema_flags:
            _append_unique(existing_flags, flag)
        ctx.usage_metadata["schema_quality_flags"] = existing_flags
    if malformed_rows:
        existing_malformed = list(ctx.usage_metadata.get("malformed_rows") or [])
        existing_malformed.extend(malformed_rows)
        ctx.usage_metadata["malformed_rows"] = existing_malformed

    original_raw = dict(raw_data) if isinstance(raw_data, Mapping) else {}
    working_data: dict[str, Any] = dict(original_raw)

    if extraction_goal == "coi_summary":
        working_data = normalize_coi_result(working_data, ctx.classification)
    elif extraction_goal == "endorsement_summary":
        working_data = normalize_endorsement_result(working_data, ctx.classification, ctx.file_hash)

    raw_cls = working_data.get("classification")
    extracted_classification = dict(raw_cls) if isinstance(raw_cls, Mapping) else {}
    if user_policy_type or user_document_type:
        model_pt = extracted_classification.get("policy_type")
        if user_policy_type and model_pt and model_pt != user_policy_type and model_pt != "unknown":
            ctx.classification_warnings.append(
                f"Model classification ({model_pt}) differs from user-selected ({user_policy_type})."
            )
        model_dt = extracted_classification.get("document_type")
        if (
            user_document_type
            and model_dt
            and model_dt != user_document_type
            and model_dt != "unknown"
        ):
            ctx.classification_warnings.append(
                f"Model document type ({model_dt}) differs from user-selected ({user_document_type})."
            )
        extracted_pt = extracted_classification.get("policy_type")
        routed_pt = ctx.classification.get("policy_type")
        if user_policy_type:
            resolved_pt = user_policy_type
        elif is_unset_policy_type(extracted_pt) and not is_unset_policy_type(routed_pt):
            resolved_pt = routed_pt
        else:
            resolved_pt = extracted_pt or routed_pt or "unknown"
        ctx.classification = {
            "document_type": (
                user_document_type
                or extracted_classification.get("document_type")
                or ctx.classification.get("document_type", "unknown")
            ),
            "policy_type": resolved_pt,
            "confidence": "high",
            "signals": ctx.classification.get("signals", ["user_selected"]),
        }
    elif extracted_classification and extracted_classification.get("policy_type"):
        incoming = extracted_classification.get("policy_type")
        routing_type = ctx.classification.get("policy_type")
        if is_unset_policy_type(incoming) and not is_unset_policy_type(routing_type):
            pass
        else:
            ctx.classification = extracted_classification

    if extraction_goal == "endorsement_summary":
        ctx.usage_metadata["policy_data_source"] = "endorsement_summary"
        raw_endorsement = working_data.get("endorsement")
        ctx.extracted_data["endorsement"] = (
            dict(raw_endorsement) if isinstance(raw_endorsement, Mapping) else {}
        )
    else:
        raw_policy = working_data.get("policy")
        raw_compliance = working_data.get("compliance")
        coverage_rows = working_data.get("coverages")
        vehicle_rows = working_data.get("vehicles")
        driver_rows = working_data.get("drivers")
        ctx.extracted_data["policy"] = dict(raw_policy) if isinstance(raw_policy, Mapping) else {}
        ctx.extracted_data["compliance"] = (
            dict(raw_compliance) if isinstance(raw_compliance, Mapping) else {}
        )
        ctx.extracted_data["coverages"] = coverage_rows if isinstance(coverage_rows, list) else []
        ctx.extracted_data["vehicles"] = vehicle_rows if isinstance(vehicle_rows, list) else []
        ctx.extracted_data["drivers"] = driver_rows if isinstance(driver_rows, list) else []
        if extraction_goal == "coi_summary":
            raw_coi = working_data.get("coi_summary")
            ctx.extracted_data["coi_summary"] = (
                dict(raw_coi) if isinstance(raw_coi, Mapping) else {}
            )
        ctx.usage_metadata["policy_data_source"] = (
            "coi_summary" if extraction_goal == "coi_summary" else "full_policy"
        )

    from policyextract.products.product_profiles import extract_profile_product_data

    active_profile = _resolve_profile(ctx, profile)
    product_data = extract_profile_product_data(active_profile, original_raw)
    if product_data is not None:
        ctx.extracted_data["product_data"] = product_data

    logger.info(f"Policy Classified: {ctx.policy_type} ({ctx.confidence})")

    if extraction_goal != "endorsement_summary" and is_unset_policy_type(
        ctx.classification.get("policy_type")
    ):
        return "Unknown Policy Type"
    return None
