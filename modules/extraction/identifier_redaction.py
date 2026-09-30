"""PDF-side helpers for identifier protection.

Page planning (text rows, image regions, risk flags), redaction and page
withholding, document side-channel stripping, and post-redaction
verification.  Orchestration lives in ``identifier_protection``; the vault
and token logic in ``identifier_vault``; detection in
``identifier_detection``.  Nothing here logs identifier values.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field, replace

import numpy as np
import pymupdf

from core.logger import logger

from .identifier_detection import (
    CONFIDENCE_HIGH,
    EIN_FORMATTED_RE,
    EMAIL_RE,
    KIND_ID,
    PHONE_VALUE_RE,
    SSN_DOTTED_RE,
    SSN_FORMATTED_RE,
    VIN_RE,
    Claims,
    Detection,
    TextRow,
    assemble_rows,
    compact,
    find_leaks,
    sweep_values,
    vin_check_digit_valid,
)
from .identifier_ocr import OCR_DPI, OcrJob, recognize_many
from .identifier_vault import IdentifierVault

MIN_PAGE_TEXT_CHARS = 25
MIN_DRAWINGS_FOR_VECTOR_PAGE = 20
NATIVE_RECT_INSET = 0.5
OCR_RECT_PAD = 2.0
OCR_CHAR_PAD = 2.0
MIN_TOKEN_FONTSIZE = 3.0
TEXT_IMAGE_MIN_HEIGHT = 8.0
TEXT_IMAGE_MIN_WIDTH = 24.0
TEXT_IMAGE_MIN_PIXEL_HEIGHT = 12
TEXT_IMAGE_MIN_PIXEL_WIDTH = 40
IMAGE_CLUSTER_GAP = 4.0
IMAGE_CLUSTER_PAGE_FRACTION = 0.6
GLYPH_VECTOR_MIN_PATHS = 40
GLYPH_VECTOR_MAX_RECT = 20.0
OCR_CLIP_PAD_X = 6.0
OCR_CLIP_PAD_Y = 4.0
# An untrusted text layer is OCR'd in the first pass; image and OCR detections
# are verified through their redaction clips instead.
UNTRUSTED_TEXT_REASONS = frozenset({"unmapped_glyphs", "type3_font", "glyph_vectors"})
WITHHELD_PAGE_NOTICE = "Page withheld before AI processing: no machine-readable text layer."
UNTRUSTED_TEXT_PAGE_NOTICE = "Page withheld before AI processing: its text layer could not be trusted and OCR is unavailable."
UNVERIFIED_PAGE_NOTICE = (
    "Page withheld before AI processing: identifier protection could not be verified on this page."
)

_CATALOG_NULL_KEYS = (
    "StructTreeRoot",
    "MarkInfo",
    "Names",
    "OpenAction",
    "AA",
    "Outlines",
    "PieceInfo",
    "Metadata",
    "Collection",
    "Threads",
    "Dests",
)
_PAGE_NULL_KEYS = ("PieceInfo", "AA", "Thumb", "B")
# /ActualText, /Alt and /E marked-content entries with literal or hex values.
_MARKED_CONTENT_RE = re.compile(
    rb"/(?:ActualText|Alt|E)\s*(?:\((?:\\.|[^\\()]|\((?:\\.|[^\\()])*\))*\)|<[0-9A-Fa-f\s]*>)"
)
_HEX_STRING_RE = re.compile(r"<([0-9A-Fa-f][0-9A-Fa-f\s]*)>")


@dataclass
class _PagePlan:
    rows: list[TextRow] = field(default_factory=list)
    detections: list[Detection] = field(default_factory=list)
    claims: Claims = field(default_factory=Claims)
    blank_rects: list[pymupdf.Rect] = field(default_factory=list)
    ocr_regions: list[pymupdf.Rect] = field(default_factory=list)
    # Per-region OCR cache keys (aligned with ocr_regions; None when the
    # region cannot reuse another page's recognition result).
    ocr_cache_keys: list[tuple | None] = field(default_factory=list)
    ocr_required: list[bool] = field(default_factory=list)
    ocr_redactions: list[pymupdf.Rect] = field(default_factory=list)
    withheld: bool = False
    withhold_reason: str | None = None
    scanned: bool = False
    risk_reasons: set[str] = field(default_factory=set)
    native_on_raster: bool = False

    @property
    def visual_risk(self) -> bool:
        """True when the page's text layer cannot be trusted and the whole
        page needs first-pass OCR (or withholding when OCR is off)."""
        return bool(self.risk_reasons & UNTRUSTED_TEXT_REASONS)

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


def _rows_from_raw(raw: dict, page_index: int) -> tuple[list[TextRow], int]:
    """Assemble rows from one rawdict; also measure unmappable (U+FFFD) runs.

    Returns the longest run of consecutive U+FFFD characters within one line
    (spaces do not break a run): isolated symbol-font bullets and checkbox
    glyphs legitimately map to U+FFFD and must not mark a page untrusted.
    """
    fragments = []
    max_run = 0
    for block in raw.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            chars = [char for span in line.get("spans", []) for char in span.get("chars", [])]
            if not chars:
                continue
            text = "".join(char["c"] for char in chars)
            run = 0
            for char in text:
                if char == "\ufffd":
                    run += 1
                    max_run = max(max_run, run)
                elif char != " ":
                    run = 0
            boxes = tuple(tuple(float(v) for v in char["bbox"]) for char in chars)
            direction = line.get("dir") or (1.0, 0.0)
            horizontal = abs(direction[1]) <= abs(direction[0])
            fragments.append((text, boxes, horizontal))
    return assemble_rows(page_index, fragments, source="native"), max_run


def native_rows(page, page_index: int) -> list[TextRow]:
    """Rows from the text layer, including rotated and invisible text."""
    # No mediabox clipping: text positioned off-page is still in the file.
    raw = page.get_text(
        "rawdict",
        flags=pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_PRESERVE_LIGATURES,
    )
    rows, _unmapped = _rows_from_raw(raw, page_index)
    return rows


def native_line_rows(page, page_index: int) -> list[TextRow]:
    raw = page.get_text(
        "rawdict",
        flags=pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_PRESERVE_LIGATURES,
    )
    rows = []
    for block in raw.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            line_rows, _unmapped = _rows_from_raw(
                {"blocks": [{"type": 0, "lines": [line]}]}, page_index
            )
            rows.extend(line_rows)
    return rows


def sweep_native_line_rows(
    plan: _PagePlan,
    line_rows: list[TextRow],
    pattern: re.Pattern[str] | None,
    kind_for=None,
) -> None:
    if pattern is None:
        return
    for row in line_rows:
        hits = sweep_values([row], pattern, Claims(), kind_for=kind_for)
        if not hits:
            continue
        index = len(plan.rows)
        plan.rows.append(row)
        for detection in hits:
            detection = replace(detection, row_index=index)
            plan.claims.add(index, detection.start, detection.end)
            plan.detections.append(detection)


def _text_capable_images(infos: list[dict], page) -> list[tuple[pymupdf.Rect, dict]]:
    """Displayed images big enough to carry readable text, with their info."""
    images = []
    for info in infos:
        rect = pymupdf.Rect(info["bbox"]) & page.rect
        if (
            rect.is_empty
            or rect.height < TEXT_IMAGE_MIN_HEIGHT
            or rect.width < TEXT_IMAGE_MIN_WIDTH
        ):
            continue
        # Images below the pixel floor cannot hold glyphs the OCR engine reads.
        if (
            info.get("height", 0) < TEXT_IMAGE_MIN_PIXEL_HEIGHT
            or info.get("width", 0) < TEXT_IMAGE_MIN_PIXEL_WIDTH
        ):
            continue
        images.append((rect, info))
    return images


def _cluster_rects(rects: list[pymupdf.Rect]) -> list[tuple[pymupdf.Rect, tuple[int, ...]]]:
    """Union rects that intersect or lie within IMAGE_CLUSTER_GAP of each other.

    Returns ``(rect, member_indexes)`` pairs so a single-image cluster can be
    recognised for the per-run OCR cache.
    """
    clusters = [[pymupdf.Rect(rect), [index]] for index, rect in enumerate(rects)]
    merged = True
    while merged:
        merged = False
        for index in range(len(clusters)):
            grown = pymupdf.Rect(
                clusters[index][0].x0 - IMAGE_CLUSTER_GAP,
                clusters[index][0].y0 - IMAGE_CLUSTER_GAP,
                clusters[index][0].x1 + IMAGE_CLUSTER_GAP,
                clusters[index][0].y1 + IMAGE_CLUSTER_GAP,
            )
            for other in range(index + 1, len(clusters)):
                if grown.intersects(clusters[other][0]):
                    clusters[index][0] |= clusters[other][0]
                    clusters[index][1] += clusters[other][1]
                    del clusters[other]
                    merged = True
                    break
            if merged:
                break
    return [(rect, tuple(members)) for rect, members in clusters]


UNMAPPED_GLYPH_MIN_RUN = 3


def _text_layer_risk_reasons(page, unmapped: int, cdrawings: list) -> set[str]:
    """Reasons the page's text layer cannot be trusted to mirror its pixels."""
    reasons: set[str] = set()
    if unmapped >= UNMAPPED_GLYPH_MIN_RUN:
        reasons.add("unmapped_glyphs")
    if any(entry[2] == "Type3" for entry in page.get_fonts(full=True)):
        reasons.add("type3_font")
    glyph_vectors = sum(
        1
        for drawing in cdrawings
        if drawing.get("fill") is not None
        and pymupdf.Rect(drawing["rect"]).width < GLYPH_VECTOR_MAX_RECT
        and pymupdf.Rect(drawing["rect"]).height < GLYPH_VECTOR_MAX_RECT
    )
    if glyph_vectors >= GLYPH_VECTOR_MIN_PATHS:
        reasons.add("glyph_vectors")
    return reasons


def _plan_page(page, page_index: int, *, use_ocr: bool) -> _PagePlan:
    raw = page.get_text(
        "rawdict",
        flags=pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_PRESERVE_LIGATURES,
    )
    rows, unmapped = _rows_from_raw(raw, page_index)
    plan = _PagePlan(rows=rows)
    text_chars = sum(len(row.text.strip()) for row in rows)

    infos = page.get_image_info(hashes=True)
    for info in infos:
        image_box = pymupdf.Rect(info["bbox"]) if info.get("bbox") else None
        if image_box is None or image_box.is_empty or not page.rect.contains(image_box):
            plan.risk_reasons.add("clipped_image")
    images = _text_capable_images(infos, page)
    clusters = _cluster_rects([rect for rect, _info in images])
    page_area = abs(page.rect)
    if (
        clusters
        and page_area > 0
        and sum(abs(rect) for rect, _members in clusters) > IMAGE_CLUSTER_PAGE_FRACTION * page_area
    ):
        # One full-page region; it is never a single-image placement.
        clusters = [(pymupdf.Rect(page.rect), tuple(range(len(images))))]

    cdrawings = page.get_cdrawings()
    plan.risk_reasons |= _text_layer_risk_reasons(page, unmapped, cdrawings)

    if "clipped_image" in plan.risk_reasons and not use_ocr:
        plan.withheld = True
        plan.withhold_reason = "unverified"
        return plan

    if text_chars < MIN_PAGE_TEXT_CHARS:
        has_raster = bool(infos)
        has_vectors = len(cdrawings) >= MIN_DRAWINGS_FOR_VECTOR_PAGE
        if has_raster or has_vectors:
            if use_ocr:
                plan.ocr_regions.append(pymupdf.Rect(page.rect))
                plan.ocr_cache_keys.append(None)
                plan.ocr_required.append(True)
                plan.scanned = True
                plan.risk_reasons.add("image")
            else:
                plan.withheld = True
                plan.withhold_reason = "no_text_layer"
        elif plan.visual_risk:
            if use_ocr:
                plan.ocr_regions.append(pymupdf.Rect(page.rect))
                plan.ocr_cache_keys.append(None)
                plan.ocr_required.append(True)
            else:
                plan.withheld = True
                plan.withhold_reason = "untrusted_text"
        return plan
    if plan.visual_risk:
        # The text layer may hide or mangle characters: detection runs over a
        # first-pass full-page OCR, or the page is withheld when OCR is off.
        if not use_ocr:
            plan.withheld = True
            plan.withhold_reason = "untrusted_text"
            return plan
        plan.ocr_regions.append(pymupdf.Rect(page.rect))
        plan.ocr_cache_keys.append(None)
        plan.ocr_required.append(True)
    for rect, members in clusters:
        key = None
        if len(members) == 1:
            image_rect, info = images[members[0]]
            digest = info.get("digest")
            transform = info.get("transform")
            if digest and transform:
                key = (
                    digest,
                    tuple(transform[:4]),
                    round(image_rect.width),
                    round(image_rect.height),
                )
        if use_ocr:
            plan.ocr_regions.append(rect)
            plan.ocr_cache_keys.append(key)
            plan.ocr_required.append(False)
        else:
            plan.blank_rects.append(rect)
        plan.risk_reasons.add("image")
    return plan


def rasterize_untrusted_page(doc, page_index: int) -> None:
    """Replace only an unreliable page's working copy with its visible pixels.

    Type3 glyph boxes can cover neighbouring rows (or an entire page). Using
    those boxes for native sweeps or MuPDF text removal destroys unrelated
    coverage facts. A rendered page keeps its visible layout while giving OCR
    and pixel redaction one consistent coordinate system. The original bytes
    remain untouched; OCR-disabled runs still withhold these pages.
    """
    page = doc[page_index]
    pixmap = page.get_pixmap(dpi=OCR_DPI, colorspace=pymupdf.csRGB, alpha=False)
    with pymupdf.open() as replacement:
        target = replacement.new_page(width=page.rect.width, height=page.rect.height)
        target.insert_image(target.rect, stream=pixmap.tobytes("png"))
        doc.delete_page(page_index)
        doc.insert_pdf(replacement, start_at=page_index)


def reconcile_ocr_detections(plan: _PagePlan) -> None:
    """Avoid overlaying competing tokens for one native/optical occurrence.

    Exact native text remains authoritative for the same printed value. OCR
    can truncate an email at a cell edge while still producing a valid email
    pattern; issuing a second token there makes restoration ambiguous.
    Keep both spans for verification, but give them the same restoration
    value. The redactor merges overlapping placements of the same token.
    """
    native = [d for d in plan.detections if d.source == "native"]
    kept = []
    for detection in plan.detections:
        if detection.source == "ocr" and "unmapped_glyphs" not in plan.risk_reasons:
            box = plan.rows[detection.row_index].span_box(detection.start, detection.end)
            value = compact(detection.value)
            for candidate in native:
                known = compact(candidate.value)
                authoritative = (
                    plan.native_on_raster
                    and candidate.confidence == CONFIDENCE_HIGH
                    and detection.kind in (candidate.kind, KIND_ID)
                )
                same_value = (
                    authoritative
                    or value == known
                    or (
                        detection.kind == "EMAIL"
                        and known.startswith(value)
                        and len(value) >= 0.75 * len(known)
                    )
                )
                if not (candidate.kind == detection.kind or authoritative):
                    continue
                if not same_value or box is None:
                    continue
                native_box = plan.rows[candidate.row_index].span_box(candidate.start, candidate.end)
                if native_box is None:
                    continue
                a, b = pymupdf.Rect(box), pymupdf.Rect(native_box)
                area = min(abs(a), abs(b))
                if area and abs(a & b) >= 0.6 * area:
                    detection = replace(detection, kind=candidate.kind, value=candidate.value)
                    break
        kept.append(detection)
    plan.detections = kept


def _fit_fontsize(token: str, rect: pymupdf.Rect) -> float:
    unit = pymupdf.get_text_length(token, fontname="helv", fontsize=1.0)
    by_width = (rect.width - 1.0) / unit if unit > 0 else rect.height
    return max(MIN_TOKEN_FONTSIZE, min(rect.height * 0.8, by_width))


def _redaction_rect(
    row: TextRow, detection: Detection, raster_native: bool = False
) -> pymupdf.Rect | None:
    if row.source != "ocr":
        box = row.span_box(detection.start, detection.end)
        if box is None:
            return None
        rect = pymupdf.Rect(box)
        if raster_native:
            return pymupdf.Rect(
                rect.x0 - OCR_RECT_PAD,
                rect.y0 - OCR_RECT_PAD,
                rect.x1 + OCR_RECT_PAD,
                rect.y1 + OCR_RECT_PAD,
            )
        inset = min(NATIVE_RECT_INSET, rect.width / 4)
        return pymupdf.Rect(rect.x0 + inset, rect.y0, rect.x1 - inset, rect.y1)
    # OCR char boxes are even-division estimates and can sit off the true ink,
    # so the value span is padded by a couple of estimated character widths and
    # clamped to its containing fragment (bounded by synthetic-space None
    # boxes).  When fewer than 4 fragment characters remain on one side, the
    # fragment edge is taken instead; the post-redaction clip re-OCR is the
    # safety net for anything still showing.
    start, end = detection.start, detection.end
    fragment_start = start
    while fragment_start > 0 and row.boxes[fragment_start - 1] is not None:
        fragment_start -= 1
    fragment_end = end
    while fragment_end < len(row.boxes) and row.boxes[fragment_end] is not None:
        fragment_end += 1
    fragment_box = row.span_box(fragment_start, fragment_end)
    value_box = row.span_box(start, end)
    if fragment_box is None or value_box is None:
        return None
    char_width = (fragment_box[2] - fragment_box[0]) / max(1, fragment_end - fragment_start)
    pad = OCR_CHAR_PAD * char_width
    x0 = fragment_box[0] if start - fragment_start < 4 else max(value_box[0] - pad, fragment_box[0])
    x1 = fragment_box[2] if fragment_end - end < 4 else min(value_box[2] + pad, fragment_box[2])
    return pymupdf.Rect(x0, value_box[1] - OCR_RECT_PAD, x1, value_box[3] + OCR_RECT_PAD)


def withhold_page(page, notice: str) -> None:
    """Blank a page entirely and print a notice where content used to be."""
    page.add_redact_annot(page.rect, fill=(1, 1, 1), cross_out=False)
    page.apply_redactions(
        images=pymupdf.PDF_REDACT_IMAGE_REMOVE,
        graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED,
        text=pymupdf.PDF_REDACT_TEXT_REMOVE,
    )
    page.insert_textbox(
        pymupdf.Rect(page.rect.x0 + 36, page.rect.y0 + 36, page.rect.x1 - 36, page.rect.y0 + 72),
        notice,
        fontname="helv",
        fontsize=10,
    )


def _redact_page(page, plan: _PagePlan, vault: IdentifierVault) -> None:
    if plan.withheld:
        notice = (
            UNTRUSTED_TEXT_PAGE_NOTICE
            if plan.withhold_reason == "untrusted_text"
            else UNVERIFIED_PAGE_NOTICE
            if plan.withhold_reason == "unverified"
            else WITHHELD_PAGE_NOTICE
        )
        withhold_page(page, notice)
        return
    added = False
    vertical_tokens = []
    placements = []
    for detection in plan.detections:
        rect = _redaction_rect(plan.rows[detection.row_index], detection, plan.native_on_raster)
        if rect is None or rect.is_empty:
            continue
        token = vault.token_for(detection.kind, detection.value, detection.source)
        if detection.source == "ocr" or plan.native_on_raster:
            plan.ocr_redactions.append(rect)
        vertical = plan.rows[detection.row_index].vertical
        for existing in placements:
            if existing[1:] == [token, vertical] and existing[0].intersects(rect):
                existing[0] |= rect
                break
        else:
            placements.append([rect, token, vertical])
    for rect, token, vertical in placements:
        if vertical:
            vertical_tokens.append((rect, token))
        page.add_redact_annot(
            rect,
            text="" if vertical else token,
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
        for rect, token in vertical_tokens:
            fontsize = _fit_fontsize(token, pymupdf.Rect(0, 0, rect.height, rect.width))
            page.insert_textbox(rect, token, fontname="helv", fontsize=fontsize, rotate=90)


def strip_side_channels(doc, bake_ok: bool) -> None:
    """Remove metadata, attachments, form fields and marked-content values.

    Runs after redaction: hidden text and widgets are still needed during
    detection.  When ``bake`` failed, widgets are deleted explicitly and the
    AcroForm catalog entry is nulled so no field value survives.
    """
    if not bake_ok:
        for page in doc:
            for widget in list(page.widgets()):
                page.delete_widget(widget)
        doc.xref_set_key(doc.pdf_catalog(), "AcroForm", "null")
    doc.scrub(
        attached_files=True,
        clean_pages=True,
        embedded_files=True,
        hidden_text=True,
        javascript=True,
        metadata=True,
        redactions=False,
        remove_links=True,
        reset_fields=True,
        reset_responses=True,
        thumbnails=True,
        xml_metadata=True,
    )
    doc.set_toc([])
    catalog = doc.pdf_catalog()
    for key in _CATALOG_NULL_KEYS:
        if doc.xref_get_key(catalog, key)[0] != "undefined":
            doc.xref_set_key(catalog, key, "null")
    for page in doc:
        for key in _PAGE_NULL_KEYS:
            if doc.xref_get_key(page.xref, key)[0] != "undefined":
                doc.xref_set_key(page.xref, key, "null")
        for link in page.get_links():
            page.delete_link(link)
        for annot in list(page.annots() or []):
            page.delete_annot(annot)
        # Marked-content property lists can carry readable strings
        # (/ActualText is the classic hidden-text channel).
        for xref in page.get_contents():
            try:
                data = doc.xref_stream(xref)
            except Exception as exc:
                logger.debug(f"unreadable content stream left as is: {type(exc).__name__}")
                continue
            if data is None:
                continue
            stripped = _MARKED_CONTENT_RE.sub(b"", data)
            if stripped != data:
                doc.update_stream(xref, stripped)


@dataclass
class VerificationReport:
    leak_pages: set[int] = field(default_factory=set)
    document_leak: bool = False
    visual_pages: tuple[int, ...] = ()
    ms: int = 0


def _residual_shapes(text: str) -> bool:
    if (
        SSN_FORMATTED_RE.search(text)
        or SSN_DOTTED_RE.search(text)
        or EIN_FORMATTED_RE.search(text)
        or EMAIL_RE.search(text)
        or PHONE_VALUE_RE.search(text)
    ):
        return True
    return any(vin_check_digit_valid(match.group(0)) for match in VIN_RE.finditer(text))


def visual_text_leak(text: str, pattern: re.Pattern[str] | None) -> bool:
    """True when rendered text still contains a protected or identifier-shaped value.

    Tokens (``POL-01H``) intentionally match none of these shapes.
    """
    if pattern is not None and pattern.search(text):
        return True
    return _residual_shapes(text)


def _decoded_xref_strings(obj: str) -> list[str]:
    """Text decoded from hex strings inside one xref object definition."""
    decoded = []
    for match in _HEX_STRING_RE.finditer(obj):
        try:
            raw = bytes.fromhex(re.sub(r"\s", "", match.group(1)))
        except ValueError:
            continue
        decoded.append(raw.decode("latin-1", errors="replace"))
        if raw.startswith(b"\xfe\xff"):
            decoded.append(raw[2:].decode("utf-16-be", errors="replace"))
    return decoded


_PLAIN_TEXT_FLAGS = pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_PRESERVE_LIGATURES


def _xref_string_entry(check, xref: int, key: str) -> str | None:
    key_type, value = check.xref_get_key(xref, key)
    return value if key_type == "string" else None


def text_and_xref_leaks(protected: bytes, pattern: re.Pattern[str] | None):
    """Checks 1 and 3: per-page text-layer leaks and document-level xref leaks."""
    leak_pages: set[int] = set()
    document_leak = False
    check = pymupdf.open(stream=protected, filetype="pdf")
    try:
        for index, page in enumerate(check):
            if visual_text_leak(page.get_text("text", flags=_PLAIN_TEXT_FLAGS), pattern):
                leak_pages.add(index)
                continue
            if any(visual_text_leak(row.text, pattern) for row in native_rows(page, index)):
                leak_pages.add(index)
        for xref in range(1, check.xref_length()):
            try:
                obj = check.xref_object(xref, compressed=True)
            except Exception as exc:
                logger.debug(f"unreadable PDF object skipped in leak check: {type(exc).__name__}")
                continue
            if not obj:
                continue
            if pattern is not None and (
                pattern.search(obj)
                or any(pattern.search(text) for text in _decoded_xref_strings(obj))
            ):
                document_leak = True
                break
            strings = _decoded_xref_strings(obj)
            if obj.lstrip().startswith("<<"):
                for key in check.xref_get_keys(xref) or ():
                    value = _xref_string_entry(check, xref, key)
                    if value:
                        strings.append(value)
            if any(_residual_shapes(text) for text in strings):
                document_leak = True
                break
    finally:
        check.close()
    return leak_pages, document_leak


def verify_document(
    protected: bytes, plans: list[_PagePlan], vault: IdentifierVault
) -> VerificationReport:
    """Re-check the protected document for residual identifier values.

    Checks: the protected text layer per page plus a document-level xref
    string scan (via ``text_and_xref_leaks``), the first-pass rows with
    detected spans masked, and a re-OCR of the padded clips of every
    OCR-sourced redaction on the protected pages.
    """
    started = time.perf_counter()
    report = VerificationReport()
    pattern = vault.combined_pattern()
    report.leak_pages, report.document_leak = text_and_xref_leaks(protected, pattern)
    for index, plan in enumerate(plans):
        if find_leaks(plan.masked_rows(), pattern):
            report.leak_pages.add(index)
    clip_pages = [(index, plan) for index, plan in enumerate(plans) if plan.ocr_redactions]
    if clip_pages:
        check = pymupdf.open(stream=protected, filetype="pdf")
        try:
            jobs: list[tuple[int, OcrJob]] = []
            scale = OCR_DPI / 72.0
            for index, plan in clip_pages:
                if index >= check.page_count:
                    continue
                page = check[index]
                pixmap = page.get_pixmap(dpi=OCR_DPI, colorspace=pymupdf.csRGB, alpha=False)
                image = np.frombuffer(pixmap.samples, dtype=np.uint8).reshape(
                    pixmap.height, pixmap.width, pixmap.n
                )
                for rect in plan.ocr_redactions:
                    clip = (
                        pymupdf.Rect(
                            rect.x0 - OCR_CLIP_PAD_X,
                            rect.y0 - OCR_CLIP_PAD_Y,
                            rect.x1 + OCR_CLIP_PAD_X,
                            rect.y1 + OCR_CLIP_PAD_Y,
                        )
                        & page.rect
                    )
                    if clip.is_empty:
                        continue
                    px0 = max(0, int((clip.x0 - page.rect.x0) * scale))
                    py0 = max(0, int((clip.y0 - page.rect.y0) * scale))
                    px1 = min(pixmap.width, round((clip.x1 - page.rect.x0) * scale))
                    py1 = min(pixmap.height, round((clip.y1 - page.rect.y0) * scale))
                    if px1 <= px0 or py1 <= py0:
                        continue
                    crop = np.ascontiguousarray(image[py0:py1, px0:px1])
                    jobs.append((index, OcrJob(image=crop, clip=clip, page_index=index)))
            report.visual_pages = tuple(sorted({index for index, _job in jobs}))
            for (index, _job), rows in zip(jobs, recognize_many([job for _index, job in jobs])):
                if any(visual_text_leak(row.text, pattern) for row in rows):
                    report.leak_pages.add(index)
        finally:
            check.close()
    report.ms = max(0, round((time.perf_counter() - started) * 1000))
    return report


__all__ = [
    "MIN_PAGE_TEXT_CHARS",
    "UNTRUSTED_TEXT_PAGE_NOTICE",
    "UNVERIFIED_PAGE_NOTICE",
    "WITHHELD_PAGE_NOTICE",
    "VerificationReport",
    "native_line_rows",
    "native_rows",
    "strip_side_channels",
    "sweep_native_line_rows",
    "text_and_xref_leaks",
    "verify_document",
    "visual_text_leak",
    "withhold_page",
]
