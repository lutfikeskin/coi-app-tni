"""Protect regulated identifiers before any document content leaves the process.

Flow for one extraction run::

    original PDF
    -> flatten forms, build text rows (native text layer; OCR for raster content)
    -> detect SSN / VIN / driver license / policy number spans
    -> issue stable tokens (``POL-01K``), redact the PDF in place
    -> verify no protected value remains readable
    -> upload the protected PDF; guard every prompt/response with the vault

The vault lives only in process memory for the duration of the run.  Extracted
results are restored to their original values before validation, persistence
and display, so downstream code never sees tokens.  Nothing in this module logs
or persists identifier values.
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field, replace
from typing import Any

import pymupdf

from core.logger import logger

from .identifier_detection import (
    CONFIDENCE_LOW,
    KIND_DL,
    KIND_ID,
    KIND_POL,
    KIND_SSN,
    KIND_VIN,
    KINDS,
    SSN_FORMATTED_RE,
    VIN_RE,
    Claims,
    Detection,
    TextRow,
    assemble_rows,
    compact,
    detect_classified,
    detect_generic,
    find_leaks,
    sweep_values,
    value_pattern,
)
from .identifier_ocr import ocr_available, ocr_rows
from .provider import StructuredGenerationRequest, StructuredGenerationResult
from .validation import ValidationFinding

MODE_ENV = "IDENTIFIER_PROTECTION"
SCANNED_ENV = "IDENTIFIER_PROTECTION_SCANNED"
MODE_ENFORCE = "enforce"
MODE_OFF = "off"
SCANNED_OCR = "ocr"
SCANNED_WITHHOLD = "withhold"

STATUS_PROTECTED = "protected"
STATUS_BLOCKED = "blocked"
STATUS_DISABLED = "disabled"

REASON_UNREADABLE = "PROTECTION_UNREADABLE"
REASON_NO_TEXT_LAYER = "PROTECTION_NO_TEXT_LAYER"
REASON_MOSTLY_WITHHELD = "PROTECTION_MOSTLY_WITHHELD"
REASON_VERIFY_FAILED = "PROTECTION_VERIFY_FAILED"
REASON_FAILED = "PROTECTION_FAILED"

# Validation reason codes (registered in validation/result.py).
CODE_PAGES_WITHHELD = "PROTECTION_PAGES_WITHHELD"
CODE_OCR_USED = "PROTECTION_OCR_USED"
CODE_TOKEN_UNRESOLVED = "PROTECTION_TOKEN_UNRESOLVED"

MIN_PAGE_TEXT_CHARS = 25
MIN_DRAWINGS_FOR_VECTOR_PAGE = 20
LARGE_IMAGE_PAGE_FRACTION = 0.04
NATIVE_RECT_INSET = 0.5
OCR_RECT_PAD = 2.0
MIN_TOKEN_FONTSIZE = 3.0
WITHHELD_PAGE_NOTICE = "Page withheld before AI processing: no machine-readable text layer."

_TOKEN_CHECK_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ"
_TOKEN_BODY = r"(SSN|VIN|DL|POL|ID)\s*-\s*(\d{2,3})\s*([A-HJ-NP-Z])"
TOKEN_RE = re.compile(rf"(?<![A-Za-z0-9]){_TOKEN_BODY}(?![A-Za-z0-9])", re.IGNORECASE)
QUOTED_TOKEN_RE = re.compile(rf'"\s*{_TOKEN_BODY}\s*"', re.IGNORECASE)

PROTECTED_TOKEN_NOTICE = (
    "\n\n--- PROTECTED IDENTIFIERS ---\n"
    "Regulated identifiers in this document were replaced before you received it "
    "with protected tokens such as POL-01K (policy numbers), VIN-02R (vehicle "
    "identification numbers), DL-03A (driver license numbers), SSN-04C (social "
    "security numbers) and ID-05H (other identifiers). Treat each token as the "
    "literal value printed at that position: copy it exactly, character for "
    "character, into the corresponding field (policy_number, vin, vehicle_vin, "
    "license_number, parent_policy_number, document_value). Never reconstruct, "
    "reformat, guess, or omit a token, and never produce a real-looking "
    "identifier in place of one.\n"
)

_KIND_LABELS = {
    KIND_POL: "policy number",
    KIND_VIN: "VIN",
    KIND_DL: "driver license number",
    KIND_SSN: "SSN",
    KIND_ID: "other identifier",
}


def protection_mode(env=None) -> str:
    source = os.environ if env is None else env
    value = (source.get(MODE_ENV) or MODE_ENFORCE).strip().lower()
    return MODE_OFF if value == MODE_OFF else MODE_ENFORCE


def scanned_policy(env=None) -> str:
    source = os.environ if env is None else env
    value = (source.get(SCANNED_ENV) or SCANNED_OCR).strip().lower()
    return SCANNED_WITHHOLD if value == SCANNED_WITHHOLD else SCANNED_OCR


def _token_check(number: int) -> str:
    return _TOKEN_CHECK_ALPHABET[(7 * number) % len(_TOKEN_CHECK_ALPHABET)]


def _format_token(kind: str, number: int) -> str:
    return f"{kind}-{number:02d}{_token_check(number)}"


class IdentifierVault:
    """In-memory, per-run mapping between protected tokens and original values."""

    def __init__(self) -> None:
        self._value_by_token: dict[str, str] = {}
        self._token_by_compact: dict[str, str] = {}
        self._kind_by_token: dict[str, str] = {}
        self._source_by_token: dict[str, str] = {}
        self._counters: dict[str, int] = {kind: 0 for kind in KINDS}
        self._patterns: dict[str, tuple[str, re.Pattern[str]]] = {}
        self.unresolved_tokens = 0
        self.prompt_detections = 0

    def token_for(self, kind: str, value: str, source: str = "native") -> str:
        key = compact(value)
        token = self._token_by_compact.get(key)
        if token is None:
            self._counters[kind] += 1
            token = _format_token(kind, self._counters[kind])
            self._token_by_compact[key] = token
            self._value_by_token[token] = value.strip()
            self._kind_by_token[token] = kind
            self._source_by_token[token] = source
            pattern = value_pattern(value)
            if pattern is not None:
                self._patterns[key] = (kind, pattern)
        elif source == "ocr" and self._source_by_token.get(token) == "ocr":
            self._source_by_token[token] = source
        return token

    @property
    def token_count(self) -> int:
        return len(self._value_by_token)

    def kind_counts(self) -> dict[str, int]:
        return {kind: self._counters[kind] for kind in KINDS}

    @property
    def ocr_token_count(self) -> int:
        return sum(1 for source in self._source_by_token.values() if source == "ocr")

    def patterns(self) -> dict[str, tuple[str, re.Pattern[str]]]:
        return dict(self._patterns)

    def leak_patterns(self) -> list[re.Pattern[str]]:
        return [pattern for _kind, pattern in self._patterns.values()]

    def _resolve(self, kind: str, number: str, check: str) -> str | None:
        token = _format_token(kind.upper(), int(number))
        if not token.endswith(check.upper()):
            return None
        return self._value_by_token.get(token)

    def protect_text(self, text: str) -> str:
        """Replace known values (any spelling) and fresh pattern hits with tokens."""
        if not text:
            return text
        for key, (_kind, pattern) in sorted(
            self._patterns.items(), key=lambda item: -len(item[0])
        ):
            token = self._token_by_compact[key]
            text = pattern.sub(token, text)
        for kind, pattern in ((KIND_SSN, SSN_FORMATTED_RE), (KIND_VIN, VIN_RE)):
            def _fresh(match: re.Match[str], kind: str = kind) -> str:
                self.prompt_detections += 1
                return self.token_for(kind, match.group(0), source="prompt")

            text = pattern.sub(_fresh, text)
        return text

    def restore_text(self, text: str) -> str:
        """Restore tokens in a JSON response; unresolvable tokens become null/empty."""
        if not text or not self.token_count:
            # Without issued tokens the model never saw the notice, so any
            # token-shaped string is document text and must stay untouched.
            return text

        def _quoted(match: re.Match[str]) -> str:
            value = self._resolve(match.group(1), match.group(2), match.group(3))
            if value is None:
                self.unresolved_tokens += 1
                return "null"
            return json.dumps(value, ensure_ascii=True)

        def _bare(match: re.Match[str]) -> str:
            value = self._resolve(match.group(1), match.group(2), match.group(3))
            if value is None:
                self.unresolved_tokens += 1
                return ""
            return json.dumps(value, ensure_ascii=True)[1:-1]

        text = QUOTED_TOKEN_RE.sub(_quoted, text)
        return TOKEN_RE.sub(_bare, text)


class ProtectedProvider:
    """Per-run provider wrapper: tokenizes outbound prompts, restores responses."""

    def __init__(self, provider, vault: IdentifierVault):
        self._provider = provider
        self._vault = vault

    def generate_structured(self, request: StructuredGenerationRequest) -> StructuredGenerationResult:
        prompt = self._vault.protect_text(request.prompt)
        if self._vault.token_count:
            prompt = prompt + PROTECTED_TOKEN_NOTICE
        result = self._provider.generate_structured(replace(request, prompt=prompt))
        return replace(result, text=self._vault.restore_text(result.text))

    def __getattr__(self, name: str):
        return getattr(self._provider, name)


@dataclass
class ProtectionResult:
    status: str
    protected_bytes: bytes | None
    vault: IdentifierVault
    page_count: int = 0
    reason_code: str | None = None
    message: str = ""
    pages_withheld: tuple[int, ...] = ()
    ocr_pages: tuple[int, ...] = ()
    images_blanked: int = 0
    low_confidence_detections: int = 0
    leak_rows: int = 0
    duration_ms: int = 0
    scanned_policy: str = SCANNED_OCR

    @property
    def blocked(self) -> bool:
        return self.status == STATUS_BLOCKED

    def findings(self) -> tuple[ValidationFinding, ...]:
        """Deterministic review findings; none carry identifier values."""
        found: list[ValidationFinding] = []
        if self.pages_withheld:
            found.append(
                ValidationFinding(
                    "WARNING",
                    CODE_PAGES_WITHHELD,
                    "document.pages",
                    None,
                    f"Pages {_page_list(self.pages_withheld)} had no machine-readable text and were "
                    "withheld from AI processing; review them manually.",
                )
            )
        if self.ocr_pages:
            found.append(
                ValidationFinding(
                    "WARNING",
                    CODE_OCR_USED,
                    "document.pages",
                    None,
                    f"Pages {_page_list(self.ocr_pages)} relied on OCR to locate identifiers; verify "
                    "policy numbers, VINs and license numbers from those pages against the document.",
                )
            )
        if self.vault.unresolved_tokens:
            found.append(
                ValidationFinding(
                    "WARNING",
                    CODE_TOKEN_UNRESOLVED,
                    "document.identifiers",
                    None,
                    f"The AI response referenced {self.vault.unresolved_tokens} protected identifier "
                    "token(s) that could not be matched; the affected fields were left empty.",
                )
            )
        return tuple(found)

    def notes(self) -> list[str]:
        notes: list[str] = []
        if self.status == STATUS_BLOCKED:
            notes.append(self.message)
        elif self.status == STATUS_DISABLED:
            notes.append("Identifier protection is disabled by configuration; the original document was sent to the AI provider.")
        else:
            counts = self.vault.kind_counts()
            parts = [
                f"{counts[kind]} {_KIND_LABELS[kind]}{'s' if counts[kind] != 1 else ''}"
                for kind in (KIND_POL, KIND_VIN, KIND_DL, KIND_SSN, KIND_ID)
                if counts[kind]
            ]
            if parts:
                notes.append(
                    "Identifier protection replaced " + ", ".join(parts) + " with tokens before AI processing."
                )
            else:
                notes.append("Identifier protection found no policy numbers, VINs, license numbers or SSNs to replace.")
            if self.images_blanked:
                notes.append(f"{self.images_blanked} embedded image(s) were blanked before AI processing.")
        notes.extend(finding.message for finding in self.findings())
        return notes

    def summary(self) -> dict[str, Any]:
        """Privacy-safe block for the result payload and run steps."""
        return {
            "status": self.status,
            "reason_code": self.reason_code,
            "scanned_policy": self.scanned_policy,
            "page_count": self.page_count,
            "detections": self.vault.kind_counts(),
            "token_count": self.vault.token_count,
            "ocr_token_count": self.vault.ocr_token_count,
            "low_confidence_detections": self.low_confidence_detections,
            "pages_withheld": list(self.pages_withheld),
            "ocr_pages": list(self.ocr_pages),
            "images_blanked": self.images_blanked,
            "unresolved_tokens": self.vault.unresolved_tokens,
            "prompt_detections": self.vault.prompt_detections,
            "duration_ms": self.duration_ms,
            "notes": self.notes(),
        }

    def step_metadata(self) -> dict[str, Any]:
        summary = self.summary()
        summary.pop("notes", None)
        summary["pages_withheld"] = len(self.pages_withheld)
        summary["ocr_pages"] = len(self.ocr_pages)
        return summary


def findings_from_summary(summary: Any) -> tuple[ValidationFinding, ...]:
    """Rebuild review findings for a cached result from its stored summary."""
    if not isinstance(summary, dict):
        return ()
    vault = IdentifierVault()
    unresolved = summary.get("unresolved_tokens")
    vault.unresolved_tokens = unresolved if isinstance(unresolved, int) and unresolved > 0 else 0
    result = ProtectionResult(
        status=str(summary.get("status") or STATUS_PROTECTED),
        protected_bytes=None,
        vault=vault,
        pages_withheld=tuple(int(p) for p in summary.get("pages_withheld") or [] if isinstance(p, int)),
        ocr_pages=tuple(int(p) for p in summary.get("ocr_pages") or [] if isinstance(p, int)),
    )
    return result.findings()


def _page_list(pages: tuple[int, ...]) -> str:
    return ", ".join(str(page) for page in pages)


@dataclass
class _PagePlan:
    rows: list[TextRow] = field(default_factory=list)
    detections: list[Detection] = field(default_factory=list)
    claims: Claims = field(default_factory=Claims)
    blank_rects: list[pymupdf.Rect] = field(default_factory=list)
    ocr_regions: list[pymupdf.Rect] = field(default_factory=list)
    ocr_redactions: list[pymupdf.Rect] = field(default_factory=list)
    withheld: bool = False
    scanned: bool = False

    def relied_on_ocr(self) -> bool:
        """True when the page's text came from OCR or OCR located an identifier."""
        return self.scanned or any(d.source == "ocr" for d in self.detections)

    def masked_rows(self) -> list[TextRow]:
        """First-pass rows with every detected span blanked out."""
        masked: list[TextRow] = []
        for index, row in enumerate(self.rows):
            chars = list(row.text)
            for detection in self.detections:
                if detection.row_index == index:
                    for position in range(detection.start, min(detection.end, len(chars))):
                        chars[position] = " "
            masked.append(TextRow(row.page_index, "".join(chars), row.boxes, row.source))
        return masked


def native_rows(page, page_index: int) -> list[TextRow]:
    """Rows from the text layer, including rotated and invisible text."""
    # No mediabox clipping: text positioned off-page is still in the file.
    raw = page.get_text(
        "rawdict",
        flags=pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_PRESERVE_LIGATURES,
    )
    fragments = []
    for block in raw.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            chars = [char for span in line.get("spans", []) for char in span.get("chars", [])]
            if not chars:
                continue
            text = "".join(char["c"] for char in chars)
            boxes = tuple(tuple(float(v) for v in char["bbox"]) for char in chars)
            fragments.append((text, boxes))
    return assemble_rows(page_index, fragments, source="native")


def _large_images(page) -> list[pymupdf.Rect]:
    page_area = abs(page.rect)
    if page_area <= 0:
        return []
    rects = []
    for info in page.get_image_info():
        rect = pymupdf.Rect(info["bbox"]) & page.rect
        if not rect.is_empty and abs(rect) >= LARGE_IMAGE_PAGE_FRACTION * page_area:
            rects.append(rect)
    return rects


def _plan_page(page, page_index: int, *, use_ocr: bool) -> _PagePlan:
    plan = _PagePlan(rows=native_rows(page, page_index))
    text_chars = sum(len(row.text.strip()) for row in plan.rows)
    large_images = _large_images(page)
    if text_chars < MIN_PAGE_TEXT_CHARS:
        has_raster = bool(page.get_images(full=False))
        has_vectors = len(page.get_drawings()) >= MIN_DRAWINGS_FOR_VECTOR_PAGE
        if has_raster or has_vectors:
            if use_ocr:
                plan.ocr_regions.append(pymupdf.Rect(page.rect))
                plan.scanned = True
            else:
                plan.withheld = True
        return plan
    for rect in large_images:
        if use_ocr:
            plan.ocr_regions.append(rect)
        else:
            plan.blank_rects.append(rect)
    return plan


def _fit_fontsize(token: str, rect: pymupdf.Rect) -> float:
    unit = pymupdf.get_text_length(token, fontname="helv", fontsize=1.0)
    by_width = (rect.width - 1.0) / unit if unit > 0 else rect.height
    return max(MIN_TOKEN_FONTSIZE, min(rect.height * 0.8, by_width))


def _redaction_rect(row: TextRow, detection: Detection) -> pymupdf.Rect | None:
    box = row.span_box(detection.start, detection.end)
    if box is None:
        return None
    rect = pymupdf.Rect(box)
    if row.source == "ocr":
        # OCR char boxes are estimates; pad relative to glyph height so that
        # no partial glyph survives at the edges.
        pad = max(OCR_RECT_PAD, 0.3 * rect.height)
        return pymupdf.Rect(rect.x0 - pad, rect.y0 - OCR_RECT_PAD, rect.x1 + pad, rect.y1 + OCR_RECT_PAD)
    inset = min(NATIVE_RECT_INSET, rect.width / 4)
    return pymupdf.Rect(rect.x0 + inset, rect.y0, rect.x1 - inset, rect.y1)


def _redact_page(page, plan: _PagePlan, vault: IdentifierVault) -> None:
    if plan.withheld:
        page.add_redact_annot(page.rect, fill=(1, 1, 1), cross_out=False)
        page.apply_redactions(
            images=pymupdf.PDF_REDACT_IMAGE_REMOVE,
            graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED,
            text=pymupdf.PDF_REDACT_TEXT_REMOVE,
        )
        page.insert_textbox(
            pymupdf.Rect(page.rect.x0 + 36, page.rect.y0 + 36, page.rect.x1 - 36, page.rect.y0 + 72),
            WITHHELD_PAGE_NOTICE,
            fontname="helv",
            fontsize=10,
        )
        return
    added = False
    for detection in plan.detections:
        rect = _redaction_rect(plan.rows[detection.row_index], detection)
        if rect is None or rect.is_empty:
            continue
        token = vault.token_for(detection.kind, detection.value, detection.source)
        if detection.source == "ocr":
            plan.ocr_redactions.append(rect)
        page.add_redact_annot(
            rect,
            text=token,
            fontname="helv",
            fontsize=_fit_fontsize(token, rect),
            fill=(1, 1, 1),
            text_color=(0, 0, 0),
            cross_out=False,
        )
        added = True
    for rect in plan.blank_rects:
        page.add_redact_annot(rect, fill=(1, 1, 1), cross_out=False)
        added = True
    if added:
        page.apply_redactions(
            images=pymupdf.PDF_REDACT_IMAGE_PIXELS,
            graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
            text=pymupdf.PDF_REDACT_TEXT_REMOVE,
        )


def _strip_document_side_channels(doc) -> None:
    """Remove metadata, attachments, outline and links that could carry values."""
    doc.set_metadata({})
    try:
        doc.del_xml_metadata()
    except Exception:
        pass
    doc.set_toc([])
    while doc.embfile_count():
        doc.embfile_del(0)
    for page in doc:
        for link in page.get_links():
            page.delete_link(link)
        for annot in list(page.annots() or []):
            page.delete_annot(annot)


def _blocked(vault, page_count, reason, message, started, scanned) -> ProtectionResult:
    return ProtectionResult(
        status=STATUS_BLOCKED,
        protected_bytes=None,
        vault=vault,
        page_count=page_count,
        reason_code=reason,
        message=message,
        duration_ms=_elapsed_ms(started),
        scanned_policy=scanned,
    )


def _elapsed_ms(started: float) -> int:
    return max(0, round((time.perf_counter() - started) * 1000))


def protect_document(
    file_bytes: bytes,
    *,
    mode: str | None = None,
    scanned: str | None = None,
) -> ProtectionResult:
    """Return a protected copy of ``file_bytes`` or a blocked result. Fails closed."""
    started = time.perf_counter()
    vault = IdentifierVault()
    mode = mode or protection_mode()
    scanned = scanned or scanned_policy()
    if mode == MODE_OFF:
        logger.warning("Identifier protection is OFF; documents are sent unprotected.")
        return ProtectionResult(
            status=STATUS_DISABLED,
            protected_bytes=file_bytes,
            vault=vault,
            duration_ms=_elapsed_ms(started),
            scanned_policy=scanned,
        )
    use_ocr = scanned == SCANNED_OCR and ocr_available()
    try:
        return _protect(file_bytes, vault, use_ocr=use_ocr, scanned=scanned, started=started)
    except Exception as exc:
        logger.error(f"Identifier protection failed closed: {type(exc).__name__}")
        return _blocked(
            vault,
            0,
            REASON_FAILED,
            "Identifier protection could not be completed for this document, so it was not sent "
            "to the AI provider. Try a different export of the document or enter the policy manually.",
            started,
            scanned,
        )


def _protect(file_bytes: bytes, vault: IdentifierVault, *, use_ocr: bool, scanned: str, started: float) -> ProtectionResult:
    try:
        doc = pymupdf.open(stream=file_bytes, filetype="pdf")
    except Exception:
        return _blocked(vault, 0, REASON_UNREADABLE, "The PDF could not be opened for identifier protection, so it was not sent to the AI provider.", started, scanned)
    if doc.needs_pass:
        return _blocked(vault, doc.page_count, REASON_UNREADABLE, "The PDF is password protected; remove the password and upload it again.", started, scanned)
    page_count = doc.page_count
    try:
        doc.bake(annots=True, widgets=True)
    except Exception:
        # Older forms may not bake; widget text is still stripped below.
        pass

    plans: list[_PagePlan] = []
    for index, page in enumerate(doc):
        plan = _plan_page(page, index, use_ocr=use_ocr)
        for region in plan.ocr_regions:
            plan.rows.extend(ocr_rows(page, region, index))
        # Column detection walks rows top to bottom, so native and OCR rows
        # must share one vertical order.
        plan.rows.sort(key=lambda row: (row.y_range or (0.0, 0.0))[0])
        plan.detections = detect_classified(plan.rows, plan.claims)
        plans.append(plan)

    withheld = tuple(index + 1 for index, plan in enumerate(plans) if plan.withheld)
    if page_count and len(withheld) * 2 > page_count:
        ocr_note = (
            "OCR is disabled by configuration" if scanned == SCANNED_WITHHOLD
            else "the OCR component is not installed"
        )
        reason = REASON_NO_TEXT_LAYER if len(withheld) == page_count else REASON_MOSTLY_WITHHELD
        return _blocked(
            vault,
            page_count,
            reason,
            f"{len(withheld)} of {page_count} pages are scanned images without a machine-readable "
            f"text layer and {ocr_note}, so identifiers on those pages cannot be protected. The "
            "document was not sent to the AI provider. Upload a digitally generated copy or enter "
            "the policy manually.",
            started,
            scanned,
        )

    # Token order is deterministic (page, row, column) so a re-run of the same
    # bytes issues identical tokens and can reuse a live provider cache.
    # Classified values are swept across every page before the recall-favoring
    # heuristics run, so a repeated policy number keeps its POL token.
    for plan in plans:
        for detection in plan.detections:
            vault.token_for(detection.kind, detection.value, detection.source)
    patterns = vault.patterns()
    for plan in plans:
        if patterns:
            plan.detections.extend(sweep_values(plan.rows, patterns, plan.claims))
        for detection in detect_generic(plan.rows, plan.claims):
            plan.detections.append(detection)
            vault.token_for(detection.kind, detection.value, detection.source)
    # Values found by the heuristics can recur on pages the heuristics did not
    # cover (a license number repeated on the declarations page), so sweep once
    # more with the complete vault.
    patterns = vault.patterns()
    for plan in plans:
        if patterns:
            plan.detections.extend(sweep_values(plan.rows, patterns, plan.claims))
        plan.detections.sort(key=lambda d: (d.row_index, d.start))
    low_confidence = sum(
        1 for plan in plans for detection in plan.detections if detection.confidence == CONFIDENCE_LOW
    )
    images_blanked = sum(len(plan.blank_rects) for plan in plans)
    # A logo or signature image that OCR scanned without finding an identifier
    # does not make the result depend on OCR.
    ocr_pages = tuple(index + 1 for index, plan in enumerate(plans) if plan.relied_on_ocr())

    for page, plan in zip(doc, plans):
        _redact_page(page, plan, vault)
    _strip_document_side_channels(doc)
    protected = doc.tobytes(garbage=3, deflate=True)
    doc.close()

    leak_rows = _verify(protected, plans, vault)
    if leak_rows:
        return _blocked(
            vault,
            page_count,
            REASON_VERIFY_FAILED,
            "Identifier protection could not verify that every protected value was removed, so the "
            "document was not sent to the AI provider. Enter the policy manually or upload a different export.",
            started,
            scanned,
        )
    return ProtectionResult(
        status=STATUS_PROTECTED,
        protected_bytes=protected,
        vault=vault,
        page_count=page_count,
        pages_withheld=withheld,
        ocr_pages=ocr_pages,
        images_blanked=images_blanked,
        low_confidence_detections=low_confidence,
        duration_ms=_elapsed_ms(started),
        scanned_policy=scanned,
    )


def _verify(protected: bytes, plans: list[_PagePlan], vault: IdentifierVault) -> int:
    """Count places where a protected value is still readable.

    Three independent checks: the text layer of the protected PDF is re-read;
    the first-pass rows (native and OCR) are re-checked with every redacted span
    blanked, which catches bookkeeping gaps; and each raster redaction clip is
    re-OCR'd on the protected page, which catches geometric misses.
    """
    patterns = vault.leak_patterns()
    if not patterns:
        return 0
    check = pymupdf.open(stream=protected, filetype="pdf")
    leaks = 0
    for index, page in enumerate(check):
        leaks += find_leaks(native_rows(page, index), patterns)
        if index >= len(plans):
            continue
        plan = plans[index]
        leaks += find_leaks(plan.masked_rows(), patterns)
        for rect in plan.ocr_redactions:
            clip = pymupdf.Rect(rect.x0 - 6, rect.y0 - 4, rect.x1 + 6, rect.y1 + 4)
            leaks += find_leaks(ocr_rows(page, clip, index), patterns)
    check.close()
    return leaks


__all__ = [
    "CODE_OCR_USED",
    "CODE_PAGES_WITHHELD",
    "CODE_TOKEN_UNRESOLVED",
    "IdentifierVault",
    "MODE_ENFORCE",
    "MODE_OFF",
    "PROTECTED_TOKEN_NOTICE",
    "ProtectedProvider",
    "ProtectionResult",
    "SCANNED_OCR",
    "SCANNED_WITHHOLD",
    "STATUS_BLOCKED",
    "STATUS_DISABLED",
    "STATUS_PROTECTED",
    "TOKEN_RE",
    "findings_from_summary",
    "protect_document",
    "protection_mode",
    "scanned_policy",
]
