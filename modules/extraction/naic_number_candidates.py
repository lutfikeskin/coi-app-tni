"""Deterministic in-memory NAIC-number candidates from DocumentRepresentation.

Conservative label-anchored extraction only. No persistence, OCR, providers,
or registry lookup. Evidence refs are geometry pointers
(`page=<n>;word=<reading_order>`), never text.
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


NAIC_NUMBER_FIELD = "policy.naic_number"
NAIC_NUMBER_EXTRACTOR_NAME = "naic_number_label_extractor"
NAIC_NUMBER_EXTRACTOR_VERSION = "1.0.0"

_NULLISH = {"", "NULL", "NONE", "N/A", "NA", "NAN", "-"}
_DIGIT5_RE = re.compile(r"^\d{5}$")
_VALUE_TOKEN_CLEAN_RE = re.compile(r"^[\s:.\-]+|[\s:.\-]+$")

# Longer phrases first (D-M07K-6).
_LABEL_PHRASES: tuple[tuple[str, ...], ...] = (
    ("naic", "number"),
    ("naic", "num"),
    ("naic", "no"),
    ("naic", "#"),
    ("naic",),
)

_CONFIG_STRING = (
    f"{NAIC_NUMBER_EXTRACTOR_NAME}|{NAIC_NUMBER_EXTRACTOR_VERSION}|"
    "labels=naic number|naic num|naic no|naic #|naic|"
    "normalize=strip-nullish-digit5|"
    "validate=exact-5-digits"
)
CONFIGURATION_FINGERPRINT = hashlib.sha256(_CONFIG_STRING.encode("utf-8")).hexdigest()

_PRODUCER_ID = f"{NAIC_NUMBER_EXTRACTOR_NAME}@{NAIC_NUMBER_EXTRACTOR_VERSION}"


def normalize_naic_number(value: str) -> str:
    """Strip; nullish → ''; accept only exact \\d{5}; preserve leading zeros.

    Digit semantics match the shared NAIC normalizer without importing it here.
    """

    text = str(value or "").strip()
    if text.upper() in _NULLISH:
        return ""
    return text if _DIGIT5_RE.fullmatch(text) else ""


def extract_naic_number_candidates(
    representation: DocumentRepresentation,
) -> tuple[FieldCandidate, ...]:
    """Conservative label-anchored single-token extraction from page word regions.

    After a label match, take the next word token only. evidence_refs:
    ``page=<n>;word=<reading_order>`` covering label + value word (geometry only).
    """

    candidates: list[FieldCandidate] = []
    for page in representation.pages:
        candidates.extend(_extract_from_page(page))
    return tuple(candidates)


def validate_naic_number_candidate(candidate: FieldCandidate) -> CandidateValidation:
    """valid iff normalize_naic_number(raw) is a non-empty 5-digit string."""

    raw = candidate.value if isinstance(candidate.value, str) else str(candidate.value or "")
    text = str(raw or "").strip()
    if not text or text.upper() in _NULLISH:
        return CandidateValidation(
            candidate=candidate, valid=False, reason_code="empty_value"
        )
    if text.isdigit():
        if len(text) == 5:
            return CandidateValidation(
                candidate=candidate, valid=True, reason_code="parseable_naic"
            )
        return CandidateValidation(
            candidate=candidate, valid=False, reason_code="wrong_length"
        )
    return CandidateValidation(
        candidate=candidate, valid=False, reason_code="invalid_characters"
    )


def resolve_naic_number_candidates(
    validations: tuple[CandidateValidation, ...],
) -> FieldResolution:
    """Dedupe valid candidates by normalize_naic_number; preserve conflicts."""

    valid = tuple(item for item in validations if item.valid)
    if not valid:
        return FieldResolution(
            field_name=NAIC_NUMBER_FIELD,
            selected=None,
            reason_code="no_valid_candidates",
        )

    by_normalized: dict[str, FieldCandidate] = {}
    for item in valid:
        raw = item.candidate.value if isinstance(item.candidate.value, str) else str(
            item.candidate.value or ""
        )
        key = normalize_naic_number(raw)
        if not key:
            continue
        by_normalized.setdefault(key, item.candidate)

    if not by_normalized:
        return FieldResolution(
            field_name=NAIC_NUMBER_FIELD,
            selected=None,
            reason_code="no_valid_candidates",
        )
    if len(by_normalized) == 1:
        return FieldResolution(
            field_name=NAIC_NUMBER_FIELD,
            selected=next(iter(by_normalized.values())),
            reason_code="single_normalized_value",
        )
    return FieldResolution(
        field_name=NAIC_NUMBER_FIELD,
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
        if value_text:
            evidence = tuple(
                _evidence_ref(page.number, words[order].reading_order)
                for order in range(index, value_index + 1)
            )
            found.append(
                FieldCandidate(
                    field_name=NAIC_NUMBER_FIELD,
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
    # Single-token compacted forms such as "naicnumber", "naic#", "naicno".
    compacted = _normalize_label_token(tokens[start]).replace(" ", "")
    for phrase in _LABEL_PHRASES:
        if compacted == "".join(phrase):
            return 1
    return 0


def _normalize_label_token(token: str) -> str:
    return _VALUE_TOKEN_CLEAN_RE.sub("", (token or "").lower())


def _token_text(region: DocumentRegion) -> str:
    return region.text or ""


def _clean_value_token(token: str) -> str:
    return _VALUE_TOKEN_CLEAN_RE.sub("", token or "").strip()


def _evidence_ref(page_number: int, reading_order: int) -> str:
    return f"page={page_number};word={reading_order}"
