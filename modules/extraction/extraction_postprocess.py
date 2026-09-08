"""Post-parse extraction response normalization and context population."""

from typing import Optional

from core.application.policy_normalization import (
    DEFAULT_STORED_POLICY_TYPE,
    is_unset_policy_type,
)
from core.logger import logger

from .extraction_response import (
    normalize_coi_result,
    normalize_endorsement_result,
)
from .extraction_types import ExtractionContext


def apply_parsed_extraction(
    raw_data: dict,
    ctx: ExtractionContext,
    extraction_goal: str,
    *,
    user_policy_type: Optional[str] = None,
    user_document_type: Optional[str] = None,
) -> Optional[str]:
    """
    Normalize parsed LLM payload into ctx and merge classification.

    Returns an early-exit error message, or None when processing should continue.
    """
    if extraction_goal == "coi_summary":
        raw_data = normalize_coi_result(raw_data, ctx.classification)
    elif extraction_goal == "endorsement_summary":
        raw_data = normalize_endorsement_result(
            raw_data, ctx.classification, ctx.file_hash
        )

    extracted_classification = raw_data.get("classification", {}) or {}
    if user_policy_type or user_document_type:
        model_pt = extracted_classification.get("policy_type")
        if (
            user_policy_type
            and model_pt
            and model_pt != user_policy_type
            and model_pt != "unknown"
        ):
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
        ctx.classification = {
            "document_type": (
                user_document_type
                or extracted_classification.get("document_type")
                or ctx.classification.get("document_type", "unknown")
            ),
            "policy_type": user_policy_type
            or extracted_classification.get("policy_type")
            or ctx.classification.get("policy_type", "unknown"),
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

    if is_unset_policy_type(ctx.classification.get("policy_type")):
        pinned = dict(ctx.classification)
        pinned["policy_type"] = DEFAULT_STORED_POLICY_TYPE
        signals = list(pinned.get("signals") or [])
        signals.append("defaulted_unknown_policy_type")
        pinned["signals"] = signals
        ctx.classification = pinned

    if extraction_goal == "endorsement_summary":
        ctx.usage_metadata["policy_data_source"] = "endorsement_summary"
        ctx.extracted_data["endorsement"] = raw_data.get("endorsement", {})
    else:
        ctx.extracted_data["policy"] = raw_data.get("policy", {})
        ctx.extracted_data["compliance"] = raw_data.get("compliance") or {}
        ctx.extracted_data["coverages"] = raw_data.get("coverages", [])
        vehicle_rows = raw_data.get("vehicles")
        driver_rows = raw_data.get("drivers")
        ctx.extracted_data["vehicles"] = (
            vehicle_rows if isinstance(vehicle_rows, list) else []
        )
        ctx.extracted_data["drivers"] = (
            driver_rows if isinstance(driver_rows, list) else []
        )
        if extraction_goal == "coi_summary":
            ctx.extracted_data["coi_summary"] = raw_data.get("coi_summary") or {}
        ctx.usage_metadata["policy_data_source"] = (
            "coi_summary" if extraction_goal == "coi_summary" else "full_policy"
        )

    logger.info(f"Policy Classified: {ctx.policy_type} ({ctx.confidence})")
    return None
