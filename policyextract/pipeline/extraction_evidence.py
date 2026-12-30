"""Conservative no-token source evidence and observe-only field grounding."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from policyextract.validation.rules import DATE_FORMATS, is_present, parse_supported_date

TRACKED_EVIDENCE_FIELDS = (
    "carrier_name",
    "underwriter_name",
    "policy_number",
    "effective_date",
    "expiration_date",
    "insured_name",
    "naic_number",
    "premium",
)

GROUNDING_STATUSES = ("found", "not_found", "uncheckable")

# Minimum non-whitespace characters across all pages to treat a document as
# having usable native text rather than being a scanned image PDF.
_MIN_NATIVE_TEXT_CHARS = 20

_GROUNDING_DATE_FORMATS = (
    *DATE_FORMATS,
    "%m/%d/%y",
    "%m-%d-%y",
    "%b %d, %Y",
    "%b %d %Y",
    "%B %d, %Y",
    "%B %d %Y",
    "%d %b %Y",
    "%d %B %Y",
    "%d-%b-%Y",
    "%d-%b-%y",
)

_MONTH_FULL = (
    "",
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
)
_MONTH_ABBR = (
    "",
    "jan",
    "feb",
    "mar",
    "apr",
    "may",
    "jun",
    "jul",
    "aug",
    "sep",
    "oct",
    "nov",
    "dec",
)
_LEGAL_SUFFIX_TOKENS = frozenset(
    {"llc", "inc", "corp", "co", "ltd", "llp", "lp", "company", "incorporated", "dba"}
)
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_VIN_COMPACT_RE = re.compile(r"[\s-]+")


@dataclass(frozen=True)
class FieldEvidence:
    """Privacy-safe observe-only grounding result for one extracted field.

    Never carries extracted document values or raw text snippets; records only
    the static schema field path, grounding verdict, optional 1-based page
    number, and matching method.
    """

    field: str
    status: str
    page_number: int | None = None
    method: str | None = None

    def __post_init__(self) -> None:
        if self.status not in GROUNDING_STATUSES:
            raise ValueError(f"Unsupported grounding status: {self.status!r}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "field": self.field,
            "status": self.status,
            "page_number": self.page_number,
            "method": self.method,
        }


def _normal(value: Any) -> str:
    return " ".join(str(value or "").casefold().split())


def _compact_alnum(value: Any) -> str:
    return _NON_ALNUM_RE.sub("", str(value or "").casefold())


def _snippet(text: str, start: int, end: int) -> str:
    left, right = max(0, start - 72), min(len(text), end + 96)
    return re.sub(r"\s+", " ", text[left:right]).strip()[:220]


def _extract_pages(
    processor,
    page_index_map: Sequence[int] | None = None,
) -> list[tuple[int, str]]:
    pages: list[tuple[int, str]] = []
    try:
        page_count = processor.get_page_count()
    except Exception:
        page_count = 0
    for page_index in range(max(0, int(page_count or 0))):
        try:
            text = processor.extract_text([page_index])
        except Exception:
            text = ""
        if isinstance(text, str) and text.strip():
            original_index = (
                int(page_index_map[page_index])
                if page_index_map is not None and 0 <= page_index < len(page_index_map)
                else page_index
            )
            pages.append((original_index, text))
    return pages


def _has_usable_native_text(pages: list[tuple[int, str]]) -> bool:
    total_chars = sum(len("".join(text.split())) for _, text in pages)
    return total_chars >= _MIN_NATIVE_TEXT_CHARS


def _parse_grounding_date(value: Any) -> date | None:
    parsed = parse_supported_date(value, _GROUNDING_DATE_FORMATS)
    if parsed is not None:
        return parsed
    if isinstance(value, str):
        # Handle dotted month abbreviations like "Jan. 5, 2026" or "Sept. 5, 2026".
        cleaned = re.sub(r"\bsept\.?\b", "Sep", value.strip(), flags=re.IGNORECASE)
        cleaned = re.sub(r"\b([A-Za-z]{3})\.\s+", r"\1 ", cleaned)
        for fmt in _GROUNDING_DATE_FORMATS:
            try:
                return datetime.strptime(cleaned, fmt).date()
            except ValueError:
                continue
    return None


def _day_ordinal_suffix(day: int) -> str:
    if 11 <= (day % 100) <= 13:
        return "th"
    return {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")


def _date_search_variants(value: date) -> tuple[str, ...]:
    """Generate common printed date representations for a calendar date."""
    y, m, d = value.year, value.month, value.day
    yy = y % 100
    d_ord = f"{d}{_day_ordinal_suffix(d)}"
    variants: list[str] = [
        f"{y:04d}-{m:02d}-{d:02d}",
        f"{y:04d}/{m:02d}/{d:02d}",
        f"{m:02d}/{d:02d}/{y:04d}",
        f"{m}/{d}/{y:04d}",
        f"{m:02d}/{d}/{y:04d}",
        f"{m}/{d:02d}/{y:04d}",
        f"{m:02d}-{d:02d}-{y:04d}",
        f"{m}-{d}-{y:04d}",
        f"{m:02d}-{d}-{y:04d}",
        f"{m}-{d:02d}-{y:04d}",
        f"{m:02d}.{d:02d}.{y:04d}",
        f"{m}.{d}.{y:04d}",
        f"{m:02d}/{d:02d}/{yy:02d}",
        f"{m}/{d}/{yy:02d}",
        f"{m:02d}/{d}/{yy:02d}",
        f"{m}/{d:02d}/{yy:02d}",
        f"{m:02d}-{d:02d}-{yy:02d}",
        f"{m}-{d}-{yy:02d}",
        f"{m:02d}.{d:02d}.{yy:02d}",
        f"{m}.{d}.{yy:02d}",
    ]
    month_names = [_MONTH_FULL[m], _MONTH_ABBR[m]]
    if m == 9:
        month_names.append("sept")
    for month_name in month_names:
        variants.extend(
            (
                f"{month_name} {d}, {y:04d}",
                f"{month_name} {d:02d}, {y:04d}",
                f"{month_name} {d_ord}, {y:04d}",
                f"{month_name}. {d}, {y:04d}",
                f"{month_name}. {d:02d}, {y:04d}",
                f"{month_name}. {d_ord}, {y:04d}",
                f"{month_name} {d} {y:04d}",
                f"{month_name} {d:02d} {y:04d}",
                f"{month_name} {d_ord} {y:04d}",
                f"{d} {month_name} {y:04d}",
                f"{d:02d} {month_name} {y:04d}",
                f"{d_ord} {month_name} {y:04d}",
                f"{d:02d}-{month_name}-{y:04d}",
                f"{d}-{month_name}-{y:04d}",
                f"{d:02d}-{month_name}-{yy:02d}",
                f"{d}-{month_name}-{yy:02d}",
            )
        )
    # Preserve order while deduplicating.
    return tuple(dict.fromkeys(variants))


def _ground_policy_number(
    field: str, value: Any, norm_pages: list[tuple[int, str, str]]
) -> FieldEvidence:
    if not is_present(value):
        return FieldEvidence(field=field, status="uncheckable", method="missing_value")
    needle = _normal(value)
    if len(needle) < 2:
        return FieldEvidence(field=field, status="uncheckable", method="value_too_short")
    for page_index, norm_text, _compact_text in norm_pages:
        if needle in norm_text:
            return FieldEvidence(
                field=field, status="found", page_number=page_index + 1, method="exact"
            )
    compact = _compact_alnum(value)
    if len(compact) >= 4:
        for page_index, _norm_text, compact_text in norm_pages:
            if compact in compact_text:
                return FieldEvidence(
                    field=field,
                    status="found",
                    page_number=page_index + 1,
                    method="normalized",
                )
    return FieldEvidence(field=field, status="not_found", method="not_in_text")


def _ground_vin(field: str, value: Any, norm_pages: list[tuple[int, str, str]]) -> FieldEvidence:
    if not is_present(value):
        return FieldEvidence(field=field, status="uncheckable", method="missing_value")
    needle = _VIN_COMPACT_RE.sub("", str(value).casefold())
    if len(needle) < 6:
        return FieldEvidence(field=field, status="uncheckable", method="value_too_short")
    for page_index, norm_text, compact_text in norm_pages:
        if needle in norm_text:
            return FieldEvidence(
                field=field, status="found", page_number=page_index + 1, method="exact"
            )
        if needle in compact_text:
            return FieldEvidence(
                field=field, status="found", page_number=page_index + 1, method="normalized"
            )
    return FieldEvidence(field=field, status="not_found", method="not_in_text")


def _ground_date(field: str, value: Any, norm_pages: list[tuple[int, str, str]]) -> FieldEvidence:
    if not is_present(value):
        return FieldEvidence(field=field, status="uncheckable", method="missing_value")
    raw_needle = _normal(value)
    for page_index, norm_text, _compact_text in norm_pages:
        if raw_needle and re.search(
            rf"(?<![a-z0-9]){re.escape(raw_needle)}(?![a-z0-9])", norm_text
        ):
            return FieldEvidence(
                field=field, status="found", page_number=page_index + 1, method="exact"
            )
    parsed = _parse_grounding_date(value)
    if parsed is not None:
        patterns = [
            re.compile(rf"(?<![a-z0-9]){re.escape(variant)}(?![a-z0-9])")
            for variant in _date_search_variants(parsed)
        ]
        for page_index, norm_text, _compact_text in norm_pages:
            if any(pattern.search(norm_text) for pattern in patterns):
                return FieldEvidence(
                    field=field,
                    status="found",
                    page_number=page_index + 1,
                    method="date_normalized",
                )
    return FieldEvidence(field=field, status="not_found", method="not_in_text")


def _name_tokens(text: str) -> list[str]:
    tokens = [token for token in _NON_ALNUM_RE.split(text.casefold()) if len(token) >= 2]
    significant = [token for token in tokens if token not in _LEGAL_SUFFIX_TOKENS]
    return significant or tokens


def _ground_insured_name(
    field: str, value: Any, norm_pages: list[tuple[int, str, str]]
) -> FieldEvidence:
    if not is_present(value):
        return FieldEvidence(field=field, status="uncheckable", method="missing_value")
    needle = _normal(value)
    if len(needle) < 2:
        return FieldEvidence(field=field, status="uncheckable", method="value_too_short")
    for page_index, norm_text, _compact_text in norm_pages:
        if needle in norm_text:
            return FieldEvidence(
                field=field, status="found", page_number=page_index + 1, method="exact"
            )

    cleaned_needle = " ".join(_NON_ALNUM_RE.sub(" ", needle).split())
    if len(cleaned_needle) >= 3:
        for page_index, norm_text, _compact_text in norm_pages:
            cleaned_page = " ".join(_NON_ALNUM_RE.sub(" ", norm_text).split())
            if cleaned_needle in cleaned_page:
                return FieldEvidence(
                    field=field,
                    status="found",
                    page_number=page_index + 1,
                    method="normalized",
                )

    tokens = _name_tokens(needle)
    if len(tokens) >= 2:
        for page_index, norm_text, _compact_text in norm_pages:
            page_tokens = set(_NON_ALNUM_RE.split(norm_text))
            if all(token in page_tokens for token in tokens):
                return FieldEvidence(
                    field=field,
                    status="found",
                    page_number=page_index + 1,
                    method="token_match",
                )
    return FieldEvidence(field=field, status="not_found", method="not_in_text")


def evaluate_field_grounding(
    processor,
    result: Mapping[str, Any],
    *,
    pages: list[tuple[int, str]] | None = None,
    page_index_map: Sequence[int] | None = None,
) -> dict[str, Any]:
    """Compute observe-only ``found``/``not_found``/``uncheckable`` grounding checks.

    Checks policy number, VINs, effective/expiration dates (with date-format
    normalization), and insured name. Scanned PDFs with no usable native text
    yield ``uncheckable`` (never ``not_found`` and never ``BLOCK``).
    """
    extracted_pages = _extract_pages(processor, page_index_map) if pages is None else pages
    text_available = _has_usable_native_text(extracted_pages)
    norm_pages = [
        (page_index, _normal(text), _compact_alnum(text)) for page_index, text in extracted_pages
    ]

    policy = result.get("policy") if isinstance(result.get("policy"), Mapping) else {}
    coi_summary = (
        result.get("coi_summary") if isinstance(result.get("coi_summary"), Mapping) else {}
    )
    endorsement = (
        result.get("endorsement") if isinstance(result.get("endorsement"), Mapping) else {}
    )
    is_endorsement = (
        result.get("policy_data_source") == "endorsement_summary"
        and not policy
        and bool(endorsement)
    )

    entries: list[FieldEvidence] = []

    def _record(check_fn, field: str, value: Any) -> None:
        if not is_present(value):
            entries.append(FieldEvidence(field=field, status="uncheckable", method="missing_value"))
            return
        if not text_available:
            entries.append(
                FieldEvidence(field=field, status="uncheckable", method="no_native_text")
            )
            return
        entries.append(check_fn(field, value, norm_pages))

    if is_endorsement:
        _record(
            _ground_policy_number,
            "endorsement.parent_policy_number",
            endorsement.get("parent_policy_number"),
        )
        _record(_ground_date, "endorsement.effective_date", endorsement.get("effective_date"))
    else:
        _record(_ground_policy_number, "policy_number", policy.get("policy_number"))
        _record(_ground_date, "effective_date", policy.get("effective_date"))
        _record(_ground_date, "expiration_date", policy.get("expiration_date"))
        insured_name = policy.get("insured_name")
        if not is_present(insured_name):
            coi_insured = coi_summary.get("insured")
            if isinstance(coi_insured, Mapping):
                insured_name = coi_insured.get("name")
        _record(_ground_insured_name, "insured_name", insured_name)

    vehicles = result.get("vehicles")
    if isinstance(vehicles, list):
        for index, row in enumerate(vehicles):
            if not isinstance(row, Mapping):
                continue
            _record(_ground_vin, f"vehicles[{index}].vin", row.get("vin"))

    counts = {status: 0 for status in GROUNDING_STATUSES}
    for entry in entries:
        counts[entry.status] += 1

    flags: list[str] = []
    if not text_available:
        flags.append("grounding_uncheckable_no_text")
    else:
        for entry in entries:
            if entry.status == "not_found":
                flags.append(f"grounding_not_found:{entry.field}")

    return {
        "text_available": text_available,
        "summary": counts,
        "fields": [entry.to_dict() for entry in entries],
        "flags": flags,
    }


def _repair_evidence(extraction_audit: dict) -> dict[str, list[dict[str, Any]]]:
    evidence: dict[str, list[dict[str, Any]]] = {}
    for key in (
        "general_liability_text_limits",
        "memo_cargo_reefer",
        "memo_physical_damage",
        "coverage_text_candidates",
    ):
        for row in extraction_audit.get(key) or []:
            if not isinstance(row, dict) or row.get("page_index") is None:
                continue
            field = row.get("field") or row.get("coverage_code")
            if not field:
                continue
            evidence.setdefault(str(field), []).append(
                {
                    "page_number": int(row["page_index"]) + 1,
                    "source": key,
                    "matched_text": str(row.get("matched_text") or "")[:220],
                }
            )
    return evidence


def build_field_evidence(
    processor,
    result: dict,
    *,
    page_index_map: Sequence[int] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Return page evidence for exact local-text matches and attach observe-only grounding.

    A missing evidence item means the local text could not safely prove the
    location. It does not lower model confidence, block scanned documents, or
    alter extracted policy data.
    """
    policy = result.get("policy") if isinstance(result.get("policy"), dict) else {}
    pages = _extract_pages(processor, page_index_map)

    audit = result.get("extraction_audit") if isinstance(result, dict) else None
    evidence = _repair_evidence(audit if isinstance(audit, dict) else {})
    for field in TRACKED_EVIDENCE_FIELDS:
        value = policy.get(field)
        needle = _normal(value)
        if not needle or len(needle) < 3:
            continue
        matches: list[tuple[int, int, int, str]] = []
        for page_index, text in pages:
            start = _normal(text).find(needle)
            if start >= 0:
                # Locate the original-text occurrence for a reviewer-facing snippet.
                original_start = text.casefold().find(str(value).casefold())
                if original_start >= 0:
                    matches.append(
                        (page_index, original_start, original_start + len(str(value)), text)
                    )
        if len(matches) == 1:
            page_index, start, end, text = matches[0]
            evidence.setdefault(field, []).append(
                {
                    "page_number": page_index + 1,
                    "source": "local_exact_match",
                    "matched_text": _snippet(text, start, end),
                }
            )

    grounding = evaluate_field_grounding(processor, result, pages=pages)
    if isinstance(result, dict):
        target_audit = result.setdefault("extraction_audit", {})
        if isinstance(target_audit, dict):
            target_audit["field_grounding"] = {
                "text_available": grounding["text_available"],
                "summary": grounding["summary"],
                "fields": grounding["fields"],
            }
            if grounding["flags"]:
                quality_flags = list(target_audit.get("quality_flags") or [])
                for flag in grounding["flags"]:
                    if flag not in quality_flags:
                        quality_flags.append(flag)
                target_audit["quality_flags"] = quality_flags
    return evidence


__all__ = [
    "GROUNDING_STATUSES",
    "TRACKED_EVIDENCE_FIELDS",
    "FieldEvidence",
    "build_field_evidence",
    "evaluate_field_grounding",
]
