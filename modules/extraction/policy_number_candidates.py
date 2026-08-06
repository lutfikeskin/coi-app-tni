"""Deterministic in-memory policy-number candidates from DocumentRepresentation.

Conservative label-anchored extraction only. No persistence, OCR, or providers.
Evidence refs are geometry pointers (`page=<n>;word=<reading_order>`), never text.
"""

from __future__ import annotations

import hashlib
import re

from core.document_intelligence_contracts import (
    CandidateValidation,
    DocumentPage,
    DocumentRegion,
    DocumentRepresentation,
    FieldCandidate,
    FieldResolution,
)


POLICY_NUMBER_FIELD = "policy.policy_number"
POLICY_NUMBER_EXTRACTOR_NAME = "policy_number_label_extractor"
POLICY_NUMBER_EXTRACTOR_VERSION = "1.0.0"

_LABEL_PHRASES: tuple[tuple[str, ...], ...] = (
    ("policy", "number"),
    ("policy", "no"),
    ("policy", "num"),
    ("policy", "#"),
)
_PLAUSIBLE_CHARSET_RE = re.compile(r"^[A-Z0-9\-\/\. ]+$")
_VALUE_TOKEN_CLEAN_RE = re.compile(r"^[\s:.\-]+|[\s:.\-]+$")
_WHITESPACE_RE = re.compile(r"\s+")

_CONFIG_STRING = (
    f"{POLICY_NUMBER_EXTRACTOR_NAME}|{POLICY_NUMBER_EXTRACTOR_VERSION}|"
    "labels=policy number|policy no|policy #|policy num|"
    "charset=A-Z0-9-/. space|"
    "normalize=strip-upper-collapse-ws|"
    "validate_len=5-30"
)
CONFIGURATION_FINGERPRINT = hashlib.sha256(_CONFIG_STRING.encode("utf-8")).hexdigest()

_PRODUCER_ID = f"{POLICY_NUMBER_EXTRACTOR_NAME}@{POLICY_NUMBER_EXTRACTOR_VERSION}"


def normalize_policy_number(value: str) -> str:
    """strip → uppercase → collapse internal whitespace. Nothing else (D-M06-5)."""

    return _WHITESPACE_RE.sub(" ", (value or "").strip().upper())


def extract_policy_number_candidates(
    representation: DocumentRepresentation,
) -> tuple[FieldCandidate, ...]:
    """Conservative label-anchored extraction from page word regions / native text."""

    candidates: list[FieldCandidate] = []
    for page in representation.pages:
        candidates.extend(_extract_from_page(page))
    return tuple(candidates)


def validate_policy_number_candidate(candidate: FieldCandidate) -> CandidateValidation:
    """valid iff 5 <= len(normalized) <= 30 and charset is A-Z 0-9 - / . space."""

    raw = candidate.value if isinstance(candidate.value, str) else str(candidate.value or "")
    normalized = normalize_policy_number(raw)
    if len(normalized) < 5:
        return CandidateValidation(candidate=candidate, valid=False, reason_code="too_short")
    if len(normalized) > 30:
        return CandidateValidation(candidate=candidate, valid=False, reason_code="too_long")
    if not _PLAUSIBLE_CHARSET_RE.fullmatch(normalized):
        return CandidateValidation(
            candidate=candidate, valid=False, reason_code="invalid_characters"
        )
    return CandidateValidation(candidate=candidate, valid=True, reason_code="plausible_format")


def resolve_policy_number(
    validations: tuple[CandidateValidation, ...],
) -> FieldResolution:
    """Dedupe valid candidates by normalized value; preserve competing distinct values."""

    valid = tuple(item for item in validations if item.valid)
    if not valid:
        return FieldResolution(
            field_name=POLICY_NUMBER_FIELD,
            selected=None,
            reason_code="no_valid_candidates",
        )

    by_normalized: dict[str, FieldCandidate] = {}
    for item in valid:
        raw = item.candidate.value if isinstance(item.candidate.value, str) else str(
            item.candidate.value or ""
        )
        key = normalize_policy_number(raw)
        by_normalized.setdefault(key, item.candidate)

    if len(by_normalized) == 1:
        return FieldResolution(
            field_name=POLICY_NUMBER_FIELD,
            selected=next(iter(by_normalized.values())),
            reason_code="single_normalized_value",
        )
    return FieldResolution(
        field_name=POLICY_NUMBER_FIELD,
        selected=None,
        reason_code="conflicting_candidates",
    )


def _extract_from_page(page: DocumentPage) -> list[FieldCandidate]:
    words = tuple(region for region in page.regions if region.kind == "word")
    if not words:
        return []

    tokens = tuple(_token_text(region) for region in words)
    found: list[FieldCandidate] = []
    index = 0
    while index < len(tokens):
        match_len = _label_match_length(tokens, index)
        if match_len == 0:
            index += 1
            continue
        value_index = index + match_len
        if value_index >= len(words):
            break
        value_text = _clean_value_token(tokens[value_index])
        if value_text and _is_plausible_token(value_text):
            evidence = tuple(
                _evidence_ref(page.number, words[order].reading_order)
                for order in range(index, value_index + 1)
            )
            found.append(
                FieldCandidate(
                    field_name=POLICY_NUMBER_FIELD,
                    value=value_text,
                    producer_id=_PRODUCER_ID,
                    evidence_refs=evidence,
                )
            )
            index = value_index + 1
            continue
        index += 1
    return found


def _label_match_length(tokens: tuple[str, ...], start: int) -> int:
    for phrase in _LABEL_PHRASES:
        length = len(phrase)
        if start + length > len(tokens):
            continue
        window = tuple(_normalize_label_token(tokens[start + offset]) for offset in range(length))
        if window == phrase:
            return length
    # Single-token forms such as "policy#" or "policy-number"
    compacted = _normalize_label_token(tokens[start]).replace(" ", "")
    for phrase in _LABEL_PHRASES:
        if compacted == "".join(phrase):
            return 1
    return 0


def _normalize_label_token(token: str) -> str:
    cleaned = _VALUE_TOKEN_CLEAN_RE.sub("", (token or "").lower())
    return cleaned


def _token_text(region: DocumentRegion) -> str:
    return region.text or ""


def _clean_value_token(token: str) -> str:
    return _VALUE_TOKEN_CLEAN_RE.sub("", token or "").strip()


def _is_plausible_token(value: str) -> bool:
    normalized = normalize_policy_number(value)
    return bool(normalized) and _PLAUSIBLE_CHARSET_RE.fullmatch(normalized) is not None


def _evidence_ref(page_number: int, reading_order: int) -> str:
    return f"page={page_number};word={reading_order}"
