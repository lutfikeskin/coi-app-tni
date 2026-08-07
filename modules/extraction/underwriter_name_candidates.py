"""Deterministic in-memory underwriter-name candidates from DocumentRepresentation.

Conservative label-anchored multi-token extraction only. No persistence, OCR,
or providers. Evidence refs are geometry pointers
(`page=<n>;word=<reading_order>`), never text.

Normalization reimplements ``canonical_field_value`` string semantics without
importing from ``core/application`` (D-M07I-5). Does not reuse routing
substring matchers or NAIC registry name normalization. Carrier brand labels
are rejected (D-M07I-8); carrier modules remain unchanged.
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


UNDERWRITER_NAME_FIELD = "policy.underwriter_name"
UNDERWRITER_NAME_EXTRACTOR_NAME = "underwriter_name_label_extractor"
UNDERWRITER_NAME_EXTRACTOR_VERSION = "1.0.0"

# Longer phrases first so "underwritten by" wins over bare "underwriter" (D-M07I-6).
_LABEL_PHRASES: tuple[tuple[str, ...], ...] = (
    ("underwritten", "by"),
    ("underwriter",),
)

# Stop before carrier/insurer labels (mutual exclusion) and second underwriter label.
_STOP_TOKENS = frozenset(
    {
        "carrier",
        "insurer",
        "underwriter",
        "underwritten",
        "naic",
        "policy",
        "effective",
        "expiration",
        "exp",
        "insured",
        "named",
        "form",
        "vin",
        "premium",
        "address",
        "city",
        "state",
        "zip",
        "street",
        "mailing",
        "mail",
        "dba",
        "trading",
        "vehicle",
        "garaging",
        "coverage",
        "limit",
        "deductible",
        "producer",
        "agency",
        "agent",
        "broker",
    }
)

_MAX_VALUE_TOKENS = 8
_MIN_NORMALIZED_LEN = 2
_MAX_NORMALIZED_LEN = 120
_ZIP_LIKE_DIGIT_LEN = 5

_LABEL_TOKEN_CLEAN_RE = re.compile(r"^[\s:.\-]+|[\s:.\-]+$")
_LEADING_COLON_RE = re.compile(r"^:+\s*")
_VALUE_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.,'\-&/]*$")
_JOINED_VALUE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.,'\-&/ ]*$")
_PURE_DIGITS_RE = re.compile(r"^\d+$")
_WHITESPACE_RE = re.compile(r"\s+")

_CONFIG_STRING = (
    f"{UNDERWRITER_NAME_EXTRACTOR_NAME}|{UNDERWRITER_NAME_EXTRACTOR_VERSION}|"
    "labels=underwritten by|underwriter|"
    "underwrittenby|underwriter|"
    "max_value_tokens=8|"
    "stop=carrier|insurer|underwriter|underwritten|naic|policy|effective|"
    "expiration|exp|insured|named|form|vin|premium|address|city|state|zip|"
    "street|mailing|mail|dba|trading|vehicle|garaging|coverage|limit|"
    "deductible|producer|agency|agent|broker|"
    "normalize=whitespace-collapse+strip+casefold|"
    "validate_len=2-120"
)
CONFIGURATION_FINGERPRINT = hashlib.sha256(_CONFIG_STRING.encode("utf-8")).hexdigest()

_PRODUCER_ID = f"{UNDERWRITER_NAME_EXTRACTOR_NAME}@{UNDERWRITER_NAME_EXTRACTOR_VERSION}"


def normalize_underwriter_name(value: str) -> str:
    """Mirror ``canonical_field_value`` string semantics (D-M07I-5)."""

    return _WHITESPACE_RE.sub(" ", str(value or "")).strip().casefold()


def extract_underwriter_name_candidates(
    representation: DocumentRepresentation,
) -> tuple[FieldCandidate, ...]:
    """Conservative label-anchored multi-token extraction from page word regions.

    After a label match, consume contiguous following word tokens until a stop
    token, max 8 tokens, or end of words. Join with single spaces to form value.
    Single-line / contiguous reading-order only — no logo/header bare-name
    heuristics, no vertical stack reconstruction.
    evidence_refs: ``page=<n>;word=<reading_order>`` covering label + all value
    words (geometry only, never text).
    """

    candidates: list[FieldCandidate] = []
    for page in representation.pages:
        candidates.extend(_extract_from_page(page))
    return tuple(candidates)


def validate_underwriter_name_candidate(candidate: FieldCandidate) -> CandidateValidation:
    """valid iff normalized length in [2, 120] and raw joined value non-empty."""

    raw = candidate.value if isinstance(candidate.value, str) else str(candidate.value or "")
    if raw.strip() == "":
        return CandidateValidation(
            candidate=candidate, valid=False, reason_code="empty_value"
        )
    if not _JOINED_VALUE_RE.fullmatch(raw.strip()):
        return CandidateValidation(
            candidate=candidate, valid=False, reason_code="implausible_charset"
        )
    normalized = normalize_underwriter_name(raw)
    if len(normalized) < _MIN_NORMALIZED_LEN:
        return CandidateValidation(
            candidate=candidate, valid=False, reason_code="too_short"
        )
    if len(normalized) > _MAX_NORMALIZED_LEN:
        return CandidateValidation(
            candidate=candidate, valid=False, reason_code="too_long"
        )
    return CandidateValidation(
        candidate=candidate, valid=True, reason_code="parseable_name"
    )


def resolve_underwriter_name(
    validations: tuple[CandidateValidation, ...],
) -> FieldResolution:
    """Dedupe valid candidates by normalize_underwriter_name; preserve conflicts."""

    valid = tuple(item for item in validations if item.valid)
    if not valid:
        return FieldResolution(
            field_name=UNDERWRITER_NAME_FIELD,
            selected=None,
            reason_code="no_valid_candidates",
        )

    by_normalized: dict[str, FieldCandidate] = {}
    for item in valid:
        raw = item.candidate.value if isinstance(item.candidate.value, str) else str(
            item.candidate.value or ""
        )
        key = normalize_underwriter_name(raw)
        by_normalized.setdefault(key, item.candidate)

    if len(by_normalized) == 1:
        return FieldResolution(
            field_name=UNDERWRITER_NAME_FIELD,
            selected=next(iter(by_normalized.values())),
            reason_code="single_normalized_value",
        )
    return FieldResolution(
        field_name=UNDERWRITER_NAME_FIELD,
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
        value_tokens, value_end = _consume_value_tokens(tokens, value_start)
        if not value_tokens:
            index += 1
            continue
        value_text = " ".join(value_tokens)
        evidence = tuple(
            _evidence_ref(page.number, words[order].reading_order)
            for order in range(index, value_end)
        )
        found.append(
            FieldCandidate(
                field_name=UNDERWRITER_NAME_FIELD,
                value=value_text,
                producer_id=_PRODUCER_ID,
                evidence_refs=evidence,
            )
        )
        index = value_end
    return found


def _consume_value_tokens(
    tokens: tuple[str, ...], start: int
) -> tuple[list[str], int]:
    """Return cleaned value tokens and the exclusive end index in ``tokens``."""

    values: list[str] = []
    index = start
    while index < len(tokens) and len(values) < _MAX_VALUE_TOKENS:
        cleaned = _clean_value_token(tokens[index])
        if not cleaned:
            break
        if _is_stop_token(cleaned):
            break
        if _is_zip_like(cleaned):
            break
        if not _VALUE_TOKEN_RE.fullmatch(cleaned):
            break
        values.append(cleaned)
        index += 1
    return values, index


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
    compacted = _normalize_label_token(tokens[start]).replace(" ", "")
    for phrase in _LABEL_PHRASES:
        if compacted == "".join(phrase):
            return 1
    return 0


def _normalize_label_token(token: str) -> str:
    return _LABEL_TOKEN_CLEAN_RE.sub("", (token or "").lower())


def _token_text(region: DocumentRegion) -> str:
    return region.text or ""


def _clean_value_token(token: str) -> str:
    return _LEADING_COLON_RE.sub("", (token or "").strip()).strip()


def _is_stop_token(token: str) -> bool:
    return _normalize_label_token(token) in _STOP_TOKENS


def _is_zip_like(token: str) -> bool:
    return bool(_PURE_DIGITS_RE.fullmatch(token)) and len(token) >= _ZIP_LIKE_DIGIT_LEN


def _evidence_ref(page_number: int, reading_order: int) -> str:
    return f"page={page_number};word={reading_order}"
