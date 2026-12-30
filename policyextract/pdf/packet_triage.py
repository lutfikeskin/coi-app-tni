"""Deterministic, provider-free page triage and slicing for >10-page PDF packets.

US commercial policy packets routinely bundle declarations, vehicle/location
schedules, 10–30 pages of standard ISO coverage-form boilerplate, and
limit-changing endorsements into a single 15–50 page PDF. Sending every page
to an extraction model increases latency and cost without improving accuracy,
while blindly rejecting >10-page PDFs blocks real agency packets.

This module uses only the native text already decoded inside the PDF sandbox
(zero extra PDF parse, zero OCR, zero provider calls) to pick the highest-value
pages within the model page budget, always returning selected indices in
ascending page order. When any page is omitted, the caller records PII-free
triage metadata and triggers deterministic ``TRUNCATED_PACKET_REVIEW`` so an
omitted-page packet can never silently ``PASS``.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from policyextract.pdf.sandbox import SandboxedPdf

__all__ = [
    "PacketTriageResult",
    "slice_sandboxed_pdf",
    "triage_packet_pages",
]

_MIN_NATIVE_PAGE_CHARS = 20

_DECLARATIONS_MARKERS = (
    "common policy declarations",
    "business auto declarations",
    "commercial auto declarations",
    "commercial general liability declarations",
    "general liability declarations",
    "cgl declarations",
    "auto policy declarations",
    "policy declarations",
    "renewal declarations",
    "declarations page",
    "certificate of liability insurance",
    "acord 25",
    "schedule of coverages",
    "coverage summary",
)

_DECLARATIONS_FIELD_MARKERS = (
    "policy number",
    "named insured",
    "policy period",
    "effective date",
    "expiration date",
    "total annual premium",
    "total policy premium",
    "total premium",
    "underwriter",
    "naic",
    "claims-made",
    "retroactive date",
)

_ENDORSEMENT_MARKERS = (
    "this endorsement changes the policy",
    "please read it carefully",
    "policy change endorsement",
    "amendatory endorsement",
    "change in limits",
    "endorsement for motor carrier",
    "mcs-90",
    "mcs 90",
    "ca 99 48",
    "cg 20 ",
    "cg 24 ",
    "cg 25 ",
    "additional insured",
    "waiver of subrogation",
    "primary and noncontributory",
    "self-insured retention",
    "deductible liability",
    "named driver exclusion",
    "driver exclusion",
    "hired auto",
    "non-owned auto",
    "deductible endorsement",
    "designated insured",
    "limit of insurance",
    "pollution liability",
)

_SCHEDULE_MARKERS = (
    "schedule of covered autos",
    "covered autos you own",
    "vehicle schedule",
    "auto schedule",
    "driver schedule",
    "listed drivers",
    "schedule of drivers",
    "schedule of locations",
    "schedule of hazards",
    "schedule of classifications",
    "classification schedule",
    "class code",
    "schedule of limits",
    "schedule of endorsements",
    "schedule of forms",
    "forms and endorsements",
    "equipment schedule",
    "cargo schedule",
    "loss payee",
    "lienholder",
    "additional interest",
    "stated amount",
    "covered auto symbol",
)

_BOILERPLATE_MARKERS = (
    "commercial auto coverage form",
    "commercial general liability coverage form",
    "business auto coverage form",
    "common policy conditions",
    "nuclear energy liability exclusion",
    "various provisions in this policy restrict coverage",
    "read the entire policy carefully",
    "section i - coverages",
    "coverage a bodily injury and property damage liability",
    "coverage b personal and advertising injury liability",
    "coverage c medical payments",
    "section ii -",
    "section iii -",
    "section iv -",
    "section v - definitions",
    "privacy notice",
    "important notice to policyholders",
    "fraud warning",
    "terrorism risk insurance act",
    "table of contents",
    "this page intentionally left blank",
)

_CGL_BASE_FORM_MARKERS = ("cg 00 01", "cg 00 02")
_CGL_BOILERPLATE_CONTEXT_MARKERS = (
    "exclusions",
    "insuring agreement",
    "insurance services office",
    "iso properties",
    "section i",
)

_VIN_RE = re.compile(r"\b(?=[A-HJ-NPR-Z0-9]{17}\b)(?=[A-HJ-NPR-Z0-9]*\d)[A-HJ-NPR-Z0-9]{17}\b")
_DOLLAR_RE = re.compile(r"\$\s*\d{1,3}(?:,\d{3})+")


@dataclass(frozen=True)
class PacketTriageResult:
    """Deterministic page-selection decision for one PDF packet."""

    original_page_count: int
    selected_indices: tuple[int, ...]
    omitted_indices: tuple[int, ...]
    selection_mode: str

    @property
    def sliced(self) -> bool:
        return len(self.selected_indices) < self.original_page_count

    def audit_metadata(self) -> dict[str, Any]:
        """PII-free triage summary safe for extraction_audit and telemetry."""
        return {
            "original_page_count": self.original_page_count,
            "selected_page_count": len(self.selected_indices),
            "omitted_page_count": len(self.omitted_indices),
            "selected_pages": [index + 1 for index in self.selected_indices],
            "omitted_pages": [index + 1 for index in self.omitted_indices],
            "selection_mode": self.selection_mode,
        }


@dataclass(frozen=True)
class _PageScore:
    index: int
    bucket: str
    score: int


def _non_whitespace_len(text: str) -> int:
    return sum(1 for ch in text if not ch.isspace())


def _score_page(index: int, raw_text: str) -> _PageScore:
    if _non_whitespace_len(raw_text) < _MIN_NATIVE_PAGE_CHARS:
        return _PageScore(index=index, bucket="blank", score=-100)

    lower = " ".join(raw_text.lower().split())
    dec_hits = sum(1 for marker in _DECLARATIONS_MARKERS if marker in lower)
    dec_field_hits = sum(1 for marker in _DECLARATIONS_FIELD_MARKERS if marker in lower)
    endorsement_hits = sum(1 for marker in _ENDORSEMENT_MARKERS if marker in lower)
    schedule_hits = sum(1 for marker in _SCHEDULE_MARKERS if marker in lower)
    boilerplate_hits = sum(1 for marker in _BOILERPLATE_MARKERS if marker in lower)
    cgl_base_form_ref = any(marker in lower for marker in _CGL_BASE_FORM_MARKERS)
    cgl_form_ref_boost = 0
    if cgl_base_form_ref:
        cgl_boilerplate_context = any(
            marker in lower for marker in _CGL_BOILERPLATE_CONTEXT_MARKERS
        )
        if boilerplate_hits > 0 or (
            cgl_boilerplate_context and dec_hits == 0 and schedule_hits == 0
        ):
            boilerplate_hits += 1
        elif dec_hits > 0 or schedule_hits > 0:
            cgl_form_ref_boost = 15
    vin_hits = min(3, len(_VIN_RE.findall(raw_text)))
    dollar_hits = min(4, len(_DOLLAR_RE.findall(raw_text)))

    has_dec = dec_hits > 0 or (dec_field_hits >= 3 and boilerplate_hits == 0)
    has_endorsement = endorsement_hits > 0 and (
        "this endorsement changes the policy" in lower
        or "endorsement" in lower
        or "mcs-90" in lower
        or "mcs 90" in lower
        or "cg 25 " in lower
        or "self-insured retention" in lower
        or "deductible liability" in lower
        or endorsement_hits >= 2
    )
    has_schedule = schedule_hits > 0 or vin_hits > 0

    score = (
        dec_hits * 55
        + dec_field_hits * 12
        + endorsement_hits * 35
        + schedule_hits * 28
        + vin_hits * 18
        + dollar_hits * 8
        + cgl_form_ref_boost
        - boilerplate_hits * 35
    )
    if index == 0 and boilerplate_hits == 0:
        score += 20

    if has_dec:
        bucket = "declarations"
        score += 100
    elif has_endorsement and boilerplate_hits == 0:
        bucket = "endorsement"
        score += 75
    elif has_schedule and boilerplate_hits == 0:
        bucket = "schedule"
        score += 60
    elif boilerplate_hits > 0 and not (has_dec or has_endorsement or has_schedule):
        bucket = "boilerplate"
        score -= 50
    else:
        bucket = "other"

    return _PageScore(index=index, bucket=bucket, score=score)


def slice_sandboxed_pdf(document: SandboxedPdf, selected_indices: Sequence[int]) -> SandboxedPdf:
    """Build an in-memory SandboxedPdf containing only ``selected_indices``."""
    pages = tuple(
        document.pages[index] for index in selected_indices if 0 <= index < len(document.pages)
    )
    return SandboxedPdf(
        page_count=len(pages),
        pages=pages,
        metadata=dict(document.metadata),
    )


def triage_packet_pages(processor: Any, *, max_model_pages: int) -> PacketTriageResult:
    """Select up to ``max_model_pages`` pages deterministically for model extraction."""
    page_count = max(0, int(processor.get_page_count()))
    budget = max(1, int(max_model_pages))
    if page_count <= budget:
        return PacketTriageResult(
            original_page_count=page_count,
            selected_indices=tuple(range(page_count)),
            omitted_indices=(),
            selection_mode="full",
        )

    document = getattr(processor, "document", None)
    pages = tuple(getattr(document, "pages", ()) or ())
    if len(pages) < page_count:
        # Fallback when a mock processor only implements extract_text().
        page_texts = [str(processor.extract_text([idx]) or "") for idx in range(page_count)]
    else:
        page_texts = [str(pages[idx].text or "") for idx in range(page_count)]

    native_count = sum(
        1 for text in page_texts if _non_whitespace_len(text) >= _MIN_NATIVE_PAGE_CHARS
    )
    if native_count == 0:
        selected = tuple(range(budget))
        omitted = tuple(range(budget, page_count))
        return PacketTriageResult(
            original_page_count=page_count,
            selected_indices=selected,
            omitted_indices=omitted,
            selection_mode="scanned_leading_pages",
        )

    scored = [_score_page(idx, text) for idx, text in enumerate(page_texts)]
    by_bucket: dict[str, list[_PageScore]] = {
        "declarations": [],
        "endorsement": [],
        "schedule": [],
        "other": [],
        "boilerplate": [],
        "blank": [],
    }
    for item in scored:
        by_bucket[item.bucket].append(item)
    for bucket_items in by_bucket.values():
        # Highest score first; ties preserve original document order.
        bucket_items.sort(key=lambda item: (-item.score, item.index))

    chosen: set[int] = set()

    def _take(items: list[_PageScore], limit: int) -> None:
        taken = 0
        for item in items:
            if len(chosen) >= budget or taken >= limit:
                break
            if item.index not in chosen:
                chosen.add(item.index)
                taken += 1

    # Reserve balanced slots so Declarations, limit-changing Endorsements, and
    # Schedules are all represented before filling remaining slots.
    dec_reserve = min(len(by_bucket["declarations"]), max(1, (budget * 2) // 5))
    end_reserve = min(len(by_bucket["endorsement"]), max(1, (budget * 3) // 10))
    _take(by_bucket["declarations"], dec_reserve)
    _take(by_bucket["endorsement"], end_reserve)
    _take(by_bucket["schedule"], budget - len(chosen))

    # Fill any leftover slots by priority bucket, then score descending.
    for bucket_name in ("declarations", "endorsement", "schedule", "other", "boilerplate", "blank"):
        if len(chosen) >= budget:
            break
        _take(by_bucket[bucket_name], budget - len(chosen))

    selected_indices = tuple(sorted(chosen))
    selected_set = set(selected_indices)
    omitted_indices = tuple(idx for idx in range(page_count) if idx not in selected_set)
    return PacketTriageResult(
        original_page_count=page_count,
        selected_indices=selected_indices,
        omitted_indices=omitted_indices,
        selection_mode="native_triage",
    )
