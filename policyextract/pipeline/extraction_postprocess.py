"""Post-parse extraction response normalization and context population."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from datetime import date, datetime
from typing import Any

from policyextract._logging import logger
from policyextract._util.naic import normalize_naic

from .extraction_response import (
    normalize_coi_result,
    normalize_endorsement_result,
)
from .extraction_types import ExtractionContext
from .policy_types import is_unset_policy_type

_FULL_POLICY_DICT_SECTIONS = ("classification", "policy")
_FULL_POLICY_LIST_SECTIONS = ("coverages", "vehicles", "drivers")
_COI_OPTIONAL_LIST_SECTIONS = ("vehicles", "drivers", "coverages")
_COI_OPTIONAL_MAPPING_SECTIONS = ("certificate_holder", "producer")
_SCALAR_COI_POLICY_FIELDS = (
    "policy_type",
    "carrier_name",
    "underwriter_name",
    "naic_number",
    "policy_number",
    "effective_date",
    "expiration_date",
    "insured_name",
    "business_name",
    "premium",
)
_AMBIGUOUS_DOCUMENT_TYPES = frozenset({"unknown", "application", "quote"})
_NULLISH_POLICY_TEXT = frozenset({"", "NULL", "NONE", "N/A", "NA", "NAN", "-"})
_IDENTITY_DATE_FORMATS = ("%Y-%m-%d", "%m/%d/%Y", "%m-%d-%Y", "%Y/%m/%d", "%m/%d/%y")
_POLICY_IDENTITY_FIELDS = (
    "carrier_name",
    "underwriter_name",
    "naic_number",
    "effective_date",
    "expiration_date",
    "policy_type",
)


def _append_unique(target: list[str], flag: str) -> None:
    if flag and flag not in target:
        target.append(flag)


def _append_malformed_row(
    malformed_rows: list[dict[str, Any]],
    *,
    section: str,
    index: int,
    reason: str,
) -> None:
    entry = {"section": section, "index": index, "reason": reason}
    if entry not in malformed_rows:
        malformed_rows.append(entry)


def _append_disagreement(
    disagreements: list[dict[str, str]],
    *,
    field: str,
    source: str,
    observed: str,
    selected: str,
) -> None:
    entry = {
        "field": field,
        "source": source,
        "observed": observed,
        "selected": selected,
    }
    if entry not in disagreements:
        disagreements.append(entry)


def _normalized_policy_number(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip().upper()
    if not cleaned or cleaned in _NULLISH_POLICY_TEXT:
        return None
    return cleaned


def _normalized_identity_text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = " ".join(value.split()).upper()
    if not cleaned or cleaned in _NULLISH_POLICY_TEXT:
        return None
    return cleaned


def _normalized_identity_naic(mapping: Mapping[str, Any]) -> str | None:
    raw = mapping.get("naic_number")
    if raw is None or (isinstance(raw, str) and raw.strip().upper() in _NULLISH_POLICY_TEXT):
        raw = mapping.get("naic")
    if raw is None or isinstance(raw, (bool, dict, list)):
        return None
    text = str(raw).strip().upper()
    if not text or text in _NULLISH_POLICY_TEXT:
        return None
    return normalize_naic(text) or text


def _normalized_identity_date(value: Any) -> str | None:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or text.upper() in _NULLISH_POLICY_TEXT:
        return None
    for fmt in _IDENTITY_DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text).date().isoformat()
    except ValueError:
        return " ".join(text.split()).upper()


def _normalized_identity_policy_type(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip().lower()
    if not cleaned or cleaned.upper() in _NULLISH_POLICY_TEXT or is_unset_policy_type(cleaned):
        return None
    return cleaned


def _policy_identity_signature(
    mapping: Mapping[str, Any], *, fallback_policy_type: Any = None
) -> dict[str, str | None]:
    policy_type = _normalized_identity_policy_type(mapping.get("policy_type"))
    if policy_type is None and fallback_policy_type is not None:
        policy_type = _normalized_identity_policy_type(fallback_policy_type)
    return {
        "carrier_name": _normalized_identity_text(mapping.get("carrier_name")),
        "underwriter_name": _normalized_identity_text(mapping.get("underwriter_name")),
        "naic_number": _normalized_identity_naic(mapping),
        "effective_date": _normalized_identity_date(mapping.get("effective_date")),
        "expiration_date": _normalized_identity_date(mapping.get("expiration_date")),
        "policy_type": policy_type,
    }


def _is_nonconflicting_policy_echo(
    existing: Mapping[str, str | None], candidate: Mapping[str, str | None]
) -> bool:
    """Return True only when every populated identity field in candidate matches existing."""
    for field in _POLICY_IDENTITY_FIELDS:
        cand_val = candidate.get(field)
        if cand_val is None:
            continue
        exist_val = existing.get(field)
        if exist_val is None or cand_val != exist_val:
            return False
    return True


def _has_non_nullish_field(mapping: Mapping[str, Any]) -> bool:
    for value in mapping.values():
        if value is None:
            continue
        if isinstance(value, str):
            if value.strip().upper() not in _NULLISH_POLICY_TEXT:
                return True
        elif isinstance(value, Mapping):
            if _has_non_nullish_field(value):
                return True
        elif isinstance(value, list):
            if value:
                return True
        else:
            return True
    return False


def detect_additional_policies(raw_data: Any) -> dict[str, Any] | None:
    """Return PII-free metadata when a full-policy response names distinct extra policies."""
    if not isinstance(raw_data, Mapping):
        return None
    primary_policy = raw_data.get("policy")
    classification = raw_data.get("classification")
    fallback_policy_type = (
        classification.get("policy_type") if isinstance(classification, Mapping) else None
    )
    primary_pn = (
        _normalized_policy_number(primary_policy.get("policy_number"))
        if isinstance(primary_policy, Mapping)
        else None
    )
    seen_by_number: dict[str, list[dict[str, str | None]]] = {}
    if primary_pn and isinstance(primary_policy, Mapping):
        seen_by_number[primary_pn] = [
            _policy_identity_signature(primary_policy, fallback_policy_type=fallback_policy_type)
        ]
    sources: list[str] = []
    additional_count = 0

    def _is_distinct_policy_entry(entry: Any) -> bool:
        if isinstance(entry, Mapping):
            if not _has_non_nullish_field(entry):
                return False
            pn = _normalized_policy_number(entry.get("policy_number"))
            signature = _policy_identity_signature(entry)
            if pn is not None:
                prior = seen_by_number.get(pn)
                if prior:
                    if any(
                        _is_nonconflicting_policy_echo(existing, signature) for existing in prior
                    ):
                        return False
                    prior.append(signature)
                    return True
                seen_by_number[pn] = [signature]
                return True
            return True
        if isinstance(entry, str):
            pn = _normalized_policy_number(entry)
            if pn is None or pn in seen_by_number:
                return False
            seen_by_number[pn] = [_policy_identity_signature({})]
            return True
        return False

    extra_policies = raw_data.get("policies")
    if isinstance(extra_policies, list):
        distinct_in_policies = 0
        primary_claimed = primary_pn is not None or (
            isinstance(primary_policy, Mapping) and _has_non_nullish_field(primary_policy)
        )
        for item in extra_policies:
            if not _is_distinct_policy_entry(item):
                continue
            if not primary_claimed:
                primary_claimed = True
                continue
            distinct_in_policies += 1
        if distinct_in_policies > 0:
            _append_unique(sources, "policies")
            additional_count += distinct_in_policies

    secondary = raw_data.get("secondary_policy")
    if secondary is not None and _is_distinct_policy_entry(secondary):
        _append_unique(sources, "secondary_policy")
        additional_count += 1

    additional_raw = raw_data.get("additional_policies")
    if isinstance(additional_raw, list):
        distinct_additional = sum(1 for item in additional_raw if _is_distinct_policy_entry(item))
        if distinct_additional > 0:
            _append_unique(sources, "additional_policies")
            additional_count += distinct_additional
    elif additional_raw is not None and _is_distinct_policy_entry(additional_raw):
        _append_unique(sources, "additional_policies")
        additional_count += 1

    if additional_count <= 0:
        return None
    return {
        "sources": sources,
        "additional_count": additional_count,
    }


def _inspect_coi_policy_rows(policies: list[Any], malformed_rows: list[dict[str, Any]]) -> None:
    for index, row in enumerate(policies):
        if not isinstance(row, Mapping):
            _append_malformed_row(
                malformed_rows,
                section="coi_summary.policies",
                index=index,
                reason="not_an_object",
            )
            continue
        limits = row.get("limits")
        if limits is not None and not isinstance(limits, Mapping):
            _append_malformed_row(
                malformed_rows,
                section="coi_summary.policies",
                index=index,
                reason="invalid_field_type",
            )
            continue
        if isinstance(limits, Mapping) and any(
            isinstance(value, (dict, list)) for value in limits.values()
        ):
            _append_malformed_row(
                malformed_rows,
                section="coi_summary.policies",
                index=index,
                reason="invalid_field_type",
            )
            continue
        if any(isinstance(row.get(field), (dict, list)) for field in _SCALAR_COI_POLICY_FIELDS):
            _append_malformed_row(
                malformed_rows,
                section="coi_summary.policies",
                index=index,
                reason="invalid_field_type",
            )


def inspect_raw_payload_structure(
    raw_data: Any,
    extraction_goal: str,
    *,
    expected_sections: Collection[str] | None = None,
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
            _append_malformed_row(
                malformed_rows,
                section="coi_summary.policies",
                index=0,
                reason="invalid_section_type",
            )
        else:
            if len(policies) > 1:
                _append_unique(flags, "multiple_policies")
            _inspect_coi_policy_rows(policies, malformed_rows)

        insured = raw_data.get("insured")
        if insured is None:
            _append_unique(flags, "missing_section:insured")
        elif not isinstance(insured, Mapping):
            _append_unique(flags, "invalid_section_type:insured")

        for key in _COI_OPTIONAL_MAPPING_SECTIONS:
            value = raw_data.get(key)
            if value is not None and not isinstance(value, Mapping):
                _append_unique(flags, f"invalid_section_type:{key}")

        for key in _COI_OPTIONAL_LIST_SECTIONS:
            value = raw_data.get(key)
            if value is not None and not isinstance(value, list):
                _append_unique(flags, f"invalid_section_type:{key}")
                _append_malformed_row(
                    malformed_rows,
                    section=key,
                    index=0,
                    reason="invalid_section_type",
                )
        return flags, malformed_rows

    if extraction_goal == "endorsement_summary":
        endorsement = raw_data.get("endorsement")
        if endorsement is not None and not isinstance(endorsement, Mapping):
            _append_unique(flags, "invalid_section_type:endorsement")
            _append_malformed_row(
                malformed_rows,
                section="endorsement",
                index=0,
                reason="invalid_section_type",
            )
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
            if expected_sections is None or key in expected_sections:
                _append_unique(flags, f"missing_section:{key}")
        elif not isinstance(value, list):
            _append_unique(flags, f"invalid_section_type:{key}")
            _append_malformed_row(
                malformed_rows,
                section=key,
                index=0,
                reason="invalid_section_type",
            )

    if detect_additional_policies(raw_data) is not None:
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


def _expected_full_policy_sections(
    ctx: ExtractionContext,
    raw_data: Any,
    profile: Any,
    *,
    user_policy_type: str | None = None,
    user_document_type: str | None = None,
) -> frozenset[str] | None:
    resolved = profile
    if resolved is None:
        from policyextract.products.product_profiles import get_product_profile

        raw_cls = raw_data.get("classification") if isinstance(raw_data, Mapping) else None
        policy_type = (
            user_policy_type
            or (raw_cls.get("policy_type") if isinstance(raw_cls, Mapping) else None)
            or ctx.classification.get("policy_type")
        )
        document_type = (
            user_document_type
            or (raw_cls.get("document_type") if isinstance(raw_cls, Mapping) else None)
            or ctx.classification.get("document_type")
        )
        resolved = get_product_profile(policy_type, document_type)
        if resolved is None and policy_type:
            resolved = get_product_profile(policy_type)
    if resolved is None:
        return None
    response_schema_fn = getattr(resolved, "response_schema", None)
    if not callable(response_schema_fn):
        return None
    schema = response_schema_fn("full_policy")
    properties = schema.get("properties") if isinstance(schema, Mapping) else None
    if not isinstance(properties, Mapping):
        return None
    return frozenset(str(key) for key in properties)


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
    expected_sections = (
        _expected_full_policy_sections(
            ctx,
            raw_data,
            profile,
            user_policy_type=user_policy_type,
            user_document_type=user_document_type,
        )
        if extraction_goal == "full_policy"
        else None
    )
    schema_flags, malformed_rows = inspect_raw_payload_structure(
        raw_data,
        extraction_goal,
        expected_sections=expected_sections,
    )
    if schema_flags:
        existing_flags = list(ctx.usage_metadata.get("schema_quality_flags") or [])
        for flag in schema_flags:
            _append_unique(existing_flags, flag)
        ctx.usage_metadata["schema_quality_flags"] = existing_flags
    if malformed_rows:
        existing_malformed = list(ctx.usage_metadata.get("malformed_rows") or [])
        for entry in malformed_rows:
            if entry not in existing_malformed:
                existing_malformed.append(entry)
        ctx.usage_metadata["malformed_rows"] = existing_malformed

    original_raw = dict(raw_data) if isinstance(raw_data, Mapping) else {}
    if extraction_goal == "full_policy":
        additional_policies = detect_additional_policies(original_raw)
        if additional_policies is not None:
            ctx.usage_metadata["multiple_policies_detected"] = additional_policies

    routed_classification = (
        dict(ctx.classification) if isinstance(ctx.classification, Mapping) else {}
    )
    routed_signals = list(routed_classification.get("signals") or [])
    routed_finish_reason = routed_classification.get("classifier_finish_reason")
    if routed_finish_reason or "classifier_finish_reason_unexpected" in routed_signals:
        ctx.usage_metadata.setdefault(
            "classifier_finish_reason",
            str(routed_finish_reason or "UNEXPECTED"),
        )

    disagreements: list[dict[str, str]] = list(
        ctx.usage_metadata.get("classifier_disagreements") or []
    )
    if user_document_type:
        routed_doc_type = routed_classification.get("routing_document_type")
        if (
            isinstance(routed_doc_type, str)
            and routed_doc_type
            and routed_doc_type != user_document_type
        ):
            _append_disagreement(
                disagreements,
                field="document_type",
                source="routing",
                observed=routed_doc_type,
                selected=user_document_type,
            )
        for signal in routed_signals:
            if isinstance(signal, str) and signal.startswith("document_type_disagreement:"):
                observed_dt = signal.split(":", 1)[1].strip()
                if observed_dt and observed_dt != user_document_type:
                    _append_disagreement(
                        disagreements,
                        field="document_type",
                        source="routing",
                        observed=observed_dt,
                        selected=user_document_type,
                    )
            elif isinstance(signal, str) and signal.startswith("text_hint:"):
                hint_dt = signal.split(":", 1)[1].strip()
                if hint_dt in _AMBIGUOUS_DOCUMENT_TYPES and hint_dt != user_document_type:
                    _append_disagreement(
                        disagreements,
                        field="document_type",
                        source="text_hint",
                        observed=hint_dt,
                        selected=user_document_type,
                    )

    raw_model_cls = original_raw.get("classification")
    model_cls = dict(raw_model_cls) if isinstance(raw_model_cls, Mapping) else {}

    working_data: dict[str, Any] = dict(original_raw)
    if extraction_goal == "coi_summary":
        working_data = normalize_coi_result(working_data, ctx.classification)
    elif extraction_goal == "endorsement_summary":
        working_data = normalize_endorsement_result(working_data, ctx.classification, ctx.file_hash)

    raw_cls = working_data.get("classification")
    extracted_classification = dict(raw_cls) if isinstance(raw_cls, Mapping) else {}
    if user_policy_type or user_document_type:
        routed_model_pt = routed_classification.get("model_policy_type")
        model_pt = (
            model_cls.get("policy_type")
            or extracted_classification.get("policy_type")
            or routed_model_pt
        )
        if user_policy_type and model_pt and model_pt != user_policy_type and model_pt != "unknown":
            warning = f"Model classification ({model_pt}) differs from user-selected ({user_policy_type})."
            if warning not in ctx.classification_warnings:
                ctx.classification_warnings.append(warning)
        if (
            user_policy_type
            and isinstance(routed_model_pt, str)
            and routed_model_pt
            and routed_model_pt != user_policy_type
            and routed_model_pt != "unknown"
        ):
            routed_warning = (
                f"Model classification ({routed_model_pt}) differs from "
                f"user-selected ({user_policy_type})."
            )
            if routed_warning not in ctx.classification_warnings:
                ctx.classification_warnings.append(routed_warning)

        explicit_model_dt = model_cls.get("document_type")
        signals = list(routed_signals) if routed_signals else ["user_selected"]
        model_document_type: str | None = None
        if (
            user_document_type
            and isinstance(explicit_model_dt, str)
            and explicit_model_dt
            and explicit_model_dt != user_document_type
        ):
            warning = (
                f"Model document type ({explicit_model_dt}) differs from "
                f"user-selected ({user_document_type})."
            )
            if warning not in ctx.classification_warnings:
                ctx.classification_warnings.append(warning)
            _append_disagreement(
                disagreements,
                field="document_type",
                source="model",
                observed=explicit_model_dt,
                selected=user_document_type,
            )
            marker = f"document_type_disagreement:{explicit_model_dt}"
            if marker not in signals:
                signals.append(marker)
            model_document_type = explicit_model_dt

        extracted_pt = extracted_classification.get("policy_type")
        routed_pt = routed_classification.get("policy_type")
        if user_policy_type:
            resolved_pt = user_policy_type
        elif is_unset_policy_type(extracted_pt) and not is_unset_policy_type(routed_pt):
            resolved_pt = routed_pt
        else:
            resolved_pt = extracted_pt or routed_pt or "unknown"

        merged_classification: dict[str, Any] = {
            "document_type": (
                user_document_type
                or extracted_classification.get("document_type")
                or routed_classification.get("document_type", "unknown")
            ),
            "policy_type": resolved_pt,
            "confidence": "high",
            "signals": signals,
        }
        if (
            user_policy_type
            and isinstance(routed_model_pt, str)
            and routed_model_pt
            and routed_model_pt != user_policy_type
            and routed_model_pt != "unknown"
        ):
            merged_classification["model_policy_type"] = routed_model_pt
        if model_document_type is not None:
            merged_classification["model_document_type"] = model_document_type
        if isinstance(routed_classification.get("routing_document_type"), str):
            merged_classification["routing_document_type"] = routed_classification[
                "routing_document_type"
            ]
        if routed_finish_reason:
            merged_classification["classifier_finish_reason"] = routed_finish_reason
        ctx.classification = merged_classification
    elif extracted_classification and extracted_classification.get("policy_type"):
        incoming = extracted_classification.get("policy_type")
        routing_type = routed_classification.get("policy_type")
        routed_doc_type = routed_classification.get("document_type")
        if is_unset_policy_type(incoming) and not is_unset_policy_type(routing_type):
            incoming_dt = extracted_classification.get("document_type")
            if incoming_dt in _AMBIGUOUS_DOCUMENT_TYPES:
                ctx.classification = {**routed_classification, "document_type": incoming_dt}
        else:
            merged_cls = dict(extracted_classification)
            merged_signals = list(merged_cls.get("signals") or [])
            if routed_finish_reason or "classifier_finish_reason_unexpected" in routed_signals:
                if "classifier_finish_reason_unexpected" not in merged_signals:
                    merged_signals.append("classifier_finish_reason_unexpected")
                if routed_finish_reason:
                    merged_cls["classifier_finish_reason"] = routed_finish_reason
            if (
                isinstance(routed_doc_type, str)
                and routed_doc_type in _AMBIGUOUS_DOCUMENT_TYPES
                and merged_cls.get("document_type") != routed_doc_type
            ):
                merged_cls["routing_document_type"] = routed_doc_type
                marker = f"document_type_disagreement:{routed_doc_type}"
                if marker not in merged_signals:
                    merged_signals.append(marker)
                _append_disagreement(
                    disagreements,
                    field="document_type",
                    source="routing",
                    observed=routed_doc_type,
                    selected=str(merged_cls.get("document_type") or ""),
                )
            if merged_signals or "signals" in merged_cls:
                merged_cls["signals"] = merged_signals
            ctx.classification = merged_cls

    if disagreements:
        ctx.usage_metadata["classifier_disagreements"] = disagreements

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
