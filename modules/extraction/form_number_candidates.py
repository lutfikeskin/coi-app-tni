"""Deterministic in-memory form-number candidates from DocumentRepresentation.

Conservative label-anchored identifier-span extraction only. No persistence,
OCR, providers, or name-stop heuristics. Evidence refs are geometry pointers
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


FORM_NUMBER_FIELD = "endorsement.endorsement_form_number"
FORM_NUMBER_EXTRACTOR_NAME = "form_number_label_extractor"
FORM_NUMBER_EXTRACTOR_VERSION = "1.0.0"

_NULLISH = {"", "NULL", "NONE", "N/A", "NA", "NAN", "-"}
_VALUE_TOKEN_CLEAN_RE = re.compile(r"^[\s:.\-]+|[\s:.\-]+$")
_WHITESPACE_RE = re.compile(r"\s+")
_IDENTIFIER_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-/]*$")
_NORMALIZED_FORM_RE = re.compile(
    r"[A-Z0-9][A-Z0-9.\-/]*(?: [A-Z0-9][A-Z0-9.\-/]*)*"
)
_MAX_VALUE_TOKENS = 6

# Longer phrases first (D-M07M-6).
_LABEL_PHRASES: tuple[tuple[str, ...], ...] = (
    ("form", "number"),
    ("form", "no"),
    ("form", "#"),
    ("form",),
)

_CONFIG_STRING = (
    f"{FORM_NUMBER_EXTRACTOR_NAME}|{FORM_NUMBER_EXTRACTOR_VERSION}|"
    "labels=form number|form no|form #|form|"
    "span=1-6-identifier-tokens|"
    "normalize=strip-nullish-upper-collapse-ws-identifier|"
    "validate=parseable-form-number"
)
CONFIGURATION_FINGERPRINT = hashlib.sha256(_CONFIG_STRING.encode("utf-8")).hexdigest()

_PRODUCER_ID = f"{FORM_NUMBER_EXTRACTOR_NAME}@{FORM_NUMBER_EXTRACTOR_VERSION}"


def normalize_form_number(value: str) -> str:
    """Uppercase, collapse whitespace, accept identifier charset form IDs only."""

    text = str(value or "").strip()
    if text.upper() in _NULLISH:
        return ""
    text = _WHITESPACE_RE.sub(" ", text).strip().upper()
    if not text:
        return ""
    if not _NORMALIZED_FORM_RE.fullmatch(text):
        return ""
    parts = text.split(" ")
    if len(parts) >= 2:
        return text
    if re.search(r"[A-Z]", parts[0]) and re.search(r"\d", parts[0]):
        return text
    return ""


def extract_form_number_candidates(
    representation: DocumentRepresentation,
) -> tuple[FieldCandidate, ...]:
    """Conservative label-anchored identifier-span extraction from page word regions.

    evidence_refs: ``page=<n>;word=<reading_order>`` covering label + all value
    words (geometry only).
    """

    candidates: list[FieldCandidate] = []
    for page in representation.pages:
        candidates.extend(_extract_from_page(page))
    return tuple(candidates)


def validate_form_number_candidate(candidate: FieldCandidate) -> CandidateValidation:
    """valid iff normalize_form_number(raw) is non-empty."""

    raw = candidate.value if isinstance(candidate.value, str) else str(candidate.value or "")
    text = str(raw or "").strip()
    if not text or text.upper() in _NULLISH:
        return CandidateValidation(
            candidate=candidate, valid=False, reason_code="empty_value"
        )
    if normalize_form_number(raw):
        return CandidateValidation(
            candidate=candidate, valid=True, reason_code="parseable_form_number"
        )
    return CandidateValidation(
        candidate=candidate, valid=False, reason_code="invalid_characters"
    )


def resolve_form_number_candidates(
    validations: tuple[CandidateValidation, ...],
) -> FieldResolution:
    """Dedupe valid candidates by normalize_form_number; preserve conflicts."""

    valid = tuple(item for item in validations if item.valid)
    if not valid:
        return FieldResolution(
            field_name=FORM_NUMBER_FIELD,
            selected=None,
            reason_code="no_valid_candidates",
        )

    by_normalized: dict[str, FieldCandidate] = {}
    for item in valid:
        raw = item.candidate.value if isinstance(item.candidate.value, str) else str(
            item.candidate.value or ""
        )
        key = normalize_form_number(raw)
        if not key:
            continue
        by_normalized.setdefault(key, item.candidate)

    if not by_normalized:
        return FieldResolution(
            field_name=FORM_NUMBER_FIELD,
            selected=None,
            reason_code="no_valid_candidates",
        )
    if len(by_normalized) == 1:
        return FieldResolution(
            field_name=FORM_NUMBER_FIELD,
            selected=next(iter(by_normalized.values())),
            reason_code="single_normalized_value",
        )
    return FieldResolution(
        field_name=FORM_NUMBER_FIELD,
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
        value_start = index + match_len
        if value_start >= len(words):
            break
        value_tokens: list[str] = []
        value_end = value_start
        while (
            value_end < len(words)
            and len(value_tokens) < _MAX_VALUE_TOKENS
        ):
            cleaned = _clean_value_token(tokens[value_end])
            if not cleaned or not _IDENTIFIER_TOKEN_RE.fullmatch(cleaned):
                break
            # Once a digit has appeared, stop before trailing letter-only prose
            # (e.g. "Named" after "CA 20 01") without using name stop-lists.
            if value_tokens and re.fullmatch(r"[A-Za-z]+", cleaned):
                if any(re.search(r"\d", token) for token in value_tokens):
                    break
            value_tokens.append(cleaned)
            value_end += 1
        if _accept_value_span(value_tokens):
            value_text = " ".join(value_tokens)
            evidence = tuple(
                _evidence_ref(page.number, words[order].reading_order)
                for order in range(index, value_end)
            )
            found.append(
                FieldCandidate(
                    field_name=FORM_NUMBER_FIELD,
                    value=value_text,
                    producer_id=_PRODUCER_ID,
                    evidence_refs=evidence,
                )
            )
            index = value_end
            continue
        index += 1
    return found


def _accept_value_span(tokens: list[str]) -> bool:
    if not tokens:
        return False
    joined = " ".join(tokens)
    # Reject pure letter prose after a form label (e.g. "Schedule of Forms").
    if not re.search(r"\d", joined):
        return False
    if len(tokens) >= 2:
        return True
    token = tokens[0]
    return bool(re.search(r"[A-Za-z]", token) and re.search(r"\d", token))


def _label_match_length(tokens: tuple[str, ...], start: int) -> int:
    for phrase in _LABEL_PHRASES:
        length = len(phrase)
        if start + length > len(tokens):
            continue
        window = tuple(
            _normalize_label_token(tokens[start + offset]) for offset in range(length)
        )
        if window == phrase:
            return length
    # Single-token compacted forms such as "formnumber", "form#", "formno".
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
