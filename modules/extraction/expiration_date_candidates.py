"""Deterministic in-memory expiration-date candidates from DocumentRepresentation.

Conservative label-anchored extraction only. No persistence, OCR, or providers.
Evidence refs are geometry pointers (`page=<n>;word=<reading_order>`), never text.
Normalization reimplements `_canonical_date` string semantics without importing
from `core/application` (D-M07C-5).
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime

from core.document_intelligence_contracts import (
    CandidateValidation,
    DocumentPage,
    DocumentRegion,
    DocumentRepresentation,
    FieldCandidate,
    FieldResolution,
)


EXPIRATION_DATE_FIELD = "policy.expiration_date"
EXPIRATION_DATE_EXTRACTOR_NAME = "expiration_date_label_extractor"
EXPIRATION_DATE_EXTRACTOR_VERSION = "1.0.0"

# Bare "expiration" / bare "exp" are intentionally NOT labels (D-M07C-6).
_LABEL_PHRASES: tuple[tuple[str, ...], ...] = (
    ("expiration", "date"),
    ("exp", "date"),
)
_DATE_PATTERNS: tuple[str, ...] = ("%Y-%m-%d", "%m/%d/%Y")
_VALUE_TOKEN_CLEAN_RE = re.compile(r"^[\s:.\-]+|[\s:.\-]+$")
_ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_MIN_YEAR = 1990
_MAX_YEAR = 2100

_CONFIG_STRING = (
    f"{EXPIRATION_DATE_EXTRACTOR_NAME}|{EXPIRATION_DATE_EXTRACTOR_VERSION}|"
    "labels=expiration date|exp date|expirationdate|expdate|"
    "formats=%Y-%m-%d|%m/%d/%Y|"
    "normalize=iso-or-casefold|"
    "validate_year=1990-2100"
)
CONFIGURATION_FINGERPRINT = hashlib.sha256(_CONFIG_STRING.encode("utf-8")).hexdigest()

_PRODUCER_ID = f"{EXPIRATION_DATE_EXTRACTOR_NAME}@{EXPIRATION_DATE_EXTRACTOR_VERSION}"


def normalize_expiration_date(value: str) -> str:
    """Mirror `_canonical_date` string semantics (D-M07C-5).

    Try ``%Y-%m-%d``, then ``%m/%d/%Y`` → ISO date string; otherwise strip + casefold.
    """

    text = str(value or "").strip()
    for pattern in _DATE_PATTERNS:
        try:
            return datetime.strptime(text, pattern).date().isoformat()
        except ValueError:
            continue
    return text.casefold()


def extract_expiration_date_candidates(
    representation: DocumentRepresentation,
) -> tuple[FieldCandidate, ...]:
    """Conservative label-anchored extraction from page word regions."""

    candidates: list[FieldCandidate] = []
    for page in representation.pages:
        candidates.extend(_extract_from_page(page))
    return tuple(candidates)


def validate_expiration_date_candidate(candidate: FieldCandidate) -> CandidateValidation:
    """valid iff normalization yields an ISO date with 1990 <= year <= 2100."""

    raw = candidate.value if isinstance(candidate.value, str) else str(candidate.value or "")
    normalized = normalize_expiration_date(raw)
    match = _ISO_DATE_RE.fullmatch(normalized)
    if match is None:
        return CandidateValidation(
            candidate=candidate, valid=False, reason_code="unparseable_date"
        )
    year = int(match.group(1))
    if year < _MIN_YEAR or year > _MAX_YEAR:
        return CandidateValidation(
            candidate=candidate, valid=False, reason_code="implausible_year"
        )
    return CandidateValidation(
        candidate=candidate, valid=True, reason_code="parseable_date"
    )


def resolve_expiration_date(
    validations: tuple[CandidateValidation, ...],
) -> FieldResolution:
    """Dedupe valid candidates by normalized ISO value; preserve conflicts."""

    valid = tuple(item for item in validations if item.valid)
    if not valid:
        return FieldResolution(
            field_name=EXPIRATION_DATE_FIELD,
            selected=None,
            reason_code="no_valid_candidates",
        )

    by_normalized: dict[str, FieldCandidate] = {}
    for item in valid:
        raw = item.candidate.value if isinstance(item.candidate.value, str) else str(
            item.candidate.value or ""
        )
        key = normalize_expiration_date(raw)
        by_normalized.setdefault(key, item.candidate)

    if len(by_normalized) == 1:
        return FieldResolution(
            field_name=EXPIRATION_DATE_FIELD,
            selected=next(iter(by_normalized.values())),
            reason_code="single_normalized_value",
        )
    return FieldResolution(
        field_name=EXPIRATION_DATE_FIELD,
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
        if value_text and _is_parseable_date_token(value_text):
            evidence = tuple(
                _evidence_ref(page.number, words[order].reading_order)
                for order in range(index, value_index + 1)
            )
            found.append(
                FieldCandidate(
                    field_name=EXPIRATION_DATE_FIELD,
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
    # Single-token forms such as "expirationdate" or "exp-date"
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


def _is_parseable_date_token(value: str) -> bool:
    text = str(value or "").strip()
    for pattern in _DATE_PATTERNS:
        try:
            datetime.strptime(text, pattern)
            return True
        except ValueError:
            continue
    return False


def _evidence_ref(page_number: int, reading_order: int) -> str:
    return f"page={page_number};word={reading_order}"
