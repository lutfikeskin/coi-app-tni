"""Deterministic document and policy routing before LLM extraction."""

import re
from collections.abc import Callable
from dataclasses import dataclass

from policyextract._logging import logger
from policyextract.contract import ROUTING_MODEL, THINKING_LEVEL
from policyextract.decision_routing import DECISION_SIGNAL
from policyextract.pdf.ops import PdfProcessor
from policyextract.pipeline.extraction_response import parse_json_response
from policyextract.pipeline.policy_types import is_unset_policy_type
from policyextract.prompting.prompts import CLASSIFY_POLICY_PROMPT
from policyextract.prompting.schemas import CLASSIFICATION_SCHEMA
from policyextract.providers.base import (
    OUTPUT_TRUNCATED_CODE,
    PROVIDER_FINISH_REASON_UNEXPECTED_CODE,
    PROVIDER_REFUSED_CODE,
    OpaqueDocumentReference,
    StructuredGenerationProvider,
    StructuredGenerationRequest,
    StructuredGenerationResult,
    classify_generation_outcome,
)
from policyextract.taxonomy import DOCUMENT_TYPES

ENDORSEMENT_FORM_RE = re.compile(r"\b(ca|cg|cp|bp|il|gl|um|ue|ur|mp|ho)\s*\d{2}\s*\d{2}\b")
_SUPPORTED_POLICY_TYPES = frozenset(
    policy_type
    for policy_type in CLASSIFICATION_SCHEMA["properties"]["policy_type"]["enum"]
    if policy_type != "unknown"
)


@dataclass(frozen=True)
class RoutingDecision:
    classification: dict
    scoped_policy_type: str | None
    extraction_goal: str | None
    extractable: bool
    skip_reason: str


def routing_needs_llm_classifier(
    user_policy_type: str | None,
    doc_type_hint: str | None,
    policy_type_hint: str | None,
    user_document_type: str | None = None,
) -> bool:
    if user_policy_type:
        return not (user_document_type or doc_type_hint)
    if user_document_type and policy_type_hint:
        return False
    return not (doc_type_hint and policy_type_hint)


def infer_policy_type_hint(processor: PdfProcessor) -> str | None:
    """Deterministic pre-pass: infer likely policy type from early-page text."""
    text = processor.early_page_text_lower()
    if not text:
        return None
    # The products layer owns the hints and their order; this module names no
    # policy type.
    from policyextract.products.product_profiles import match_policy_text_hint

    return match_policy_text_hint(text)


def infer_document_type_hint(processor: PdfProcessor) -> str | None:
    """
    Deterministic pre-pass: infer document_type from early-page text.

    Returns one of declarations_page, renewal_declarations,
    certificate_of_insurance, memorandum, endorsement, quote, application,
    or None when ambiguous (multiple competing signals).
    """
    text = processor.early_page_text_lower()
    if not text:
        return None

    matches: list[str] = []

    if "memorandum of insurance" in text:
        matches.append("memorandum")
    if (
        "this certificate is issued as a matter of information" in text
        or "certificate of liability insurance" in text
        or ("acord" in text and re.search(r"\bacord\s*25\b", text))
        or "certificate holder" in text
    ):
        matches.append("certificate_of_insurance")
    if (
        "this is not a binder" in text
        or "this is a quote" in text
        or "quotation" in text
        or "indication of coverage" in text
    ):
        matches.append("quote")
    if (
        "application for insurance" in text
        or "insurance application" in text
        or "policy application" in text
        or "commercial auto application" in text
        or "personal auto application" in text
        or "applicant signature" in text
        or "applicant's signature" in text
        or "signature of applicant" in text
        or re.search(r"(?:^|\n)\s*application\s*(?:\n|$)", text)
    ):
        matches.append("application")

    has_dec_marker = (
        "declarations page" in text
        or "policy declarations" in text
        or "automobile policy declarations" in text
        or "auto policy declarations" in text
        or "commercial general liability declarations" in text
        or "general liability declarations" in text
        or "cgl declarations" in text
        or "business auto declarations" in text
        or "commercial auto declarations" in text
        or "coverage part declarations" in text
    )
    has_renewal_marker = "renewal" in text and has_dec_marker
    has_endorsement_marker = bool("endorsement" in text and ENDORSEMENT_FORM_RE.search(text))

    if has_renewal_marker:
        matches.append("renewal_declarations")
    elif has_dec_marker:
        matches.append("declarations_page")

    if has_endorsement_marker and not has_dec_marker:
        matches.append("endorsement")

    matches = list(dict.fromkeys(matches))
    if not matches:
        return None
    # A document that declares itself a quote is never extractable, even when
    # generic Application or other document labels also occur in its text.
    if "quote" in matches:
        return "quote"
    if len(matches) == 1:
        return matches[0]
    if set(matches) == {"declarations_page", "renewal_declarations"}:
        return "renewal_declarations"
    return None


def carrier_name_from_early_text(text_lower: str, carrier_keys: list[str]) -> str:
    """Match longest carrier key contained in early-page text (deterministic)."""
    if not text_lower.strip():
        return ""
    names = sorted(carrier_keys, key=len, reverse=True)
    for name in names:
        if name.lower() in text_lower:
            return name
    return ""


def classify_policy(
    transport: StructuredGenerationProvider,
    *,
    uploaded_file: OpaqueDocumentReference | None,
    correlation_id: str | None = None,
    on_response: Callable[[StructuredGenerationResult], None] | None = None,
) -> dict:
    """Lightweight LLM classification pass over the uploaded document.

    ``on_response`` receives the provider response before it is parsed, so the
    caller can count the call's usage even when the response does not parse.
    """
    request = StructuredGenerationRequest(
        model=ROUTING_MODEL,
        prompt=CLASSIFY_POLICY_PROMPT,
        response_schema=CLASSIFICATION_SCHEMA,
        document=uploaded_file,
        thinking_level=THINKING_LEVEL,
        request_type="classification",
        correlation_id=correlation_id,
    )
    response = transport.generate_structured(request)
    if on_response is not None:
        on_response(response)
    outcome_code, detail_reason = classify_generation_outcome(response)
    if outcome_code in {OUTPUT_TRUNCATED_CODE, PROVIDER_REFUSED_CODE}:
        logger.warning(
            "Classification response unusable due to provider outcome=%s detail=%s",
            outcome_code,
            detail_reason,
        )
        return {
            "document_type": "unknown",
            "policy_type": "unknown",
            "confidence": "low",
            "signals": [f"classifier_{outcome_code.lower()}"],
        }
    parsed = parse_json_response(response.text)
    if outcome_code == PROVIDER_FINISH_REASON_UNEXPECTED_CODE:
        logger.warning("Classification finished with unexpected reason=%s", detail_reason)
        reason_detail = detail_reason or "UNEXPECTED"
        if not parsed:
            return {
                "document_type": "unknown",
                "policy_type": "unknown",
                "confidence": "low",
                "signals": ["classifier_finish_reason_unexpected"],
                "classifier_finish_reason": reason_detail,
            }
        signals = list(parsed.get("signals") or [])
        if "classifier_finish_reason_unexpected" not in signals:
            signals.append("classifier_finish_reason_unexpected")
        return {
            **parsed,
            "confidence": "low",
            "signals": signals,
            "classifier_finish_reason": reason_detail,
        }
    return parsed


def _lookup_taxonomy(doc_type: str) -> tuple[str | None, bool]:
    doc_meta = DOCUMENT_TYPES.get(doc_type, DOCUMENT_TYPES["unknown"])
    return doc_meta.get("extraction_goal"), doc_meta.get("extractable") is not False


def effective_extraction_goal(decision: RoutingDecision) -> str:
    """Resolve taxonomy goal for extractable documents."""
    if not decision.extractable:
        return decision.extraction_goal or "full_policy"
    if decision.extraction_goal:
        return decision.extraction_goal
    logger.warning(
        "Extractable document missing extraction_goal; defaulting to full_policy "
        f"(document_type={decision.classification.get('document_type')})"
    )
    return "full_policy"


def _pin_user_document_type(classification: dict, user_document_type: str | None) -> dict:
    if not user_document_type:
        return classification
    inferred = classification.get("document_type")
    signals = list(classification.get("signals") or [])
    if "user_selected" not in signals:
        signals.append("user_selected")
    pinned = dict(classification)
    if inferred and inferred != user_document_type:
        marker = f"document_type_disagreement:{inferred}"
        if marker not in signals:
            signals.append(marker)
        pinned["routing_document_type"] = inferred
    pinned["document_type"] = user_document_type
    pinned["signals"] = signals
    return pinned


def _resolve_unset_policy_type(
    classification: dict,
    scoped_policy_type: str | None,
) -> tuple[dict, str | None]:
    """Fill an unset classification from a real scoped hint. Leave low-confidence
    classified products unscoped, and leave auto-detect unknown unscoped.
    """
    classified = classification.get("policy_type")
    if not is_unset_policy_type(classified):
        return classification, scoped_policy_type
    if not scoped_policy_type:
        return classification, None
    pinned = dict(classification)
    pinned["policy_type"] = scoped_policy_type
    signals = list(pinned.get("signals") or [])
    signals.append("defaulted_unknown_policy_type")
    pinned["signals"] = signals
    return pinned, scoped_policy_type


def resolve_routing(
    *,
    processor: PdfProcessor,
    user_policy_type: str | None,
    classify_fn: Callable[[], dict],
    user_document_type: str | None = None,
) -> RoutingDecision:
    """Resolve classification, scoped policy type, and extraction goal."""
    doc_type_hint = infer_document_type_hint(processor)
    policy_type_hint = infer_policy_type_hint(processor)

    if user_policy_type:
        if user_document_type or doc_type_hint:
            detected_doc = doc_type_hint or user_document_type
            classification = {
                "document_type": detected_doc,
                "policy_type": user_policy_type,
                "confidence": "high",
                "signals": ["user_selected"]
                + ([f"text_hint:{doc_type_hint}"] if doc_type_hint else []),
            }
            scoped_policy_type = user_policy_type
            skip_reason = "user_pinned"
            logger.info(
                "User-selected policy type: "
                f"{user_policy_type}; classifier skipped "
                f"(document_type={detected_doc}, source={'text_hint' if doc_type_hint else 'user_document_type'})"
            )
        else:
            classified = classify_fn()
            detected_doc = classified.get("document_type") or "unknown"
            signals = ["user_selected"] + [
                sig for sig in (classified.get("signals") or []) if sig != "user_selected"
            ]
            classification = {
                "document_type": detected_doc,
                "policy_type": user_policy_type,
                "confidence": "high",
                "signals": signals,
            }
            classified_pt = classified.get("policy_type")
            if (
                isinstance(classified_pt, str)
                and classified_pt
                and classified_pt not in {user_policy_type, "unknown"}
            ):
                classification["model_policy_type"] = classified_pt
            if classified.get("classifier_finish_reason"):
                classification["classifier_finish_reason"] = classified["classifier_finish_reason"]
            scoped_policy_type = user_policy_type
            decided = DECISION_SIGNAL in (classified.get("signals") or [])
            skip_reason = "decision" if decided else "llm"
            logger.info(
                "User-selected policy type without document hint: "
                f"{user_policy_type}; classifier resolved document_type={detected_doc}"
            )
    elif user_document_type and policy_type_hint:
        detected_doc = doc_type_hint or user_document_type
        classification = {
            "document_type": detected_doc,
            "policy_type": policy_type_hint,
            "confidence": "high",
            "signals": ["user_selected", f"text_hint:{policy_type_hint}"]
            + ([f"text_hint:{doc_type_hint}"] if doc_type_hint else []),
        }
        scoped_policy_type = policy_type_hint
        skip_reason = "user_pinned"
        logger.info(
            "User-selected document type: "
            f"{user_document_type}; classifier skipped "
            f"(policy_type={policy_type_hint})"
        )
    elif doc_type_hint and policy_type_hint:
        classification = {
            "document_type": doc_type_hint,
            "policy_type": policy_type_hint,
            "confidence": "high",
            "signals": ["text_hint"],
        }
        scoped_policy_type = policy_type_hint
        skip_reason = "text_hints"
        logger.info(
            "Classifier skipped via text hints: "
            f"document_type={doc_type_hint}, policy_type={policy_type_hint}"
        )
    else:
        classification = classify_fn()
        policy_type = classification.get("policy_type", "unknown")
        confidence = classification.get("confidence", "unknown")
        logger.info(f"Routing classification: {policy_type} ({confidence})")

        scoped_policy_type = None
        if policy_type != "unknown" and confidence in {"high", "medium"}:
            scoped_policy_type = policy_type
        elif policy_type_hint in _SUPPORTED_POLICY_TYPES and (
            policy_type == "unknown" or confidence == "low"
        ):
            scoped_policy_type = policy_type_hint
        decided = DECISION_SIGNAL in (classification.get("signals") or [])
        skip_reason = "decision" if decided else "llm"

    classification = _pin_user_document_type(classification, user_document_type)
    classification, scoped_policy_type = _resolve_unset_policy_type(
        classification,
        scoped_policy_type,
    )
    doc_type = classification.get("document_type", "unknown")
    extraction_goal, extractable = _lookup_taxonomy(doc_type)
    return RoutingDecision(
        classification=classification,
        scoped_policy_type=scoped_policy_type,
        extraction_goal=extraction_goal,
        extractable=extractable,
        skip_reason=skip_reason,
    )
