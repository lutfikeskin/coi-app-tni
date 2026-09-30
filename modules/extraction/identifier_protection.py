"""Protect regulated identifiers before any document content leaves the process.

Flow for one extraction run::

    original PDF
    -> flatten forms, build text rows (native text layer; OCR for raster content)
    -> detect SSN / VIN / driver license / policy number spans
    -> issue stable tokens (``POL-01K``), redact the PDF in place
    -> verify no protected value remains readable (withhold unverifiable pages)
    -> upload the protected PDF; guard every prompt/response with the vault

The vault lives only in process memory for the duration of the run.  Extracted
results are restored to their original values before validation, persistence
and display, so downstream code never sees tokens.  Nothing in this module logs
or persists identifier values.
"""

from __future__ import annotations

import hashlib
import os
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pymupdf

from core.logger import logger

from .identifier_detection import (
    CONFIDENCE_LOW,
    KIND_DL,
    KIND_DOB,
    KIND_EIN,
    KIND_EMAIL,
    KIND_ID,
    KIND_PHONE,
    KIND_POL,
    KIND_SSN,
    KIND_VIN,
    TextRow,
    detect_classified,
    detect_generic,
    sweep_values,
)
from .identifier_ocr import ocr_available, ocr_workers, recognize_many, render_region
from .identifier_redaction import (
    UNVERIFIED_PAGE_NOTICE,
    WITHHELD_PAGE_NOTICE,
    _PagePlan,
    _plan_page,
    _redact_page,
    native_line_rows,
    native_rows,
    rasterize_untrusted_page,
    reconcile_ocr_detections,
    strip_side_channels,
    sweep_native_line_rows,
    text_and_xref_leaks,
    verify_document,
    withhold_page,
)
from .identifier_vault import (
    _KIND_LABELS,
    PROTECTED_TOKEN_NOTICE,
    TOKEN_RE,
    IdentifierVault,
    ProtectedProvider,
)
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
CODE_IMAGES_WITHHELD = "PROTECTION_IMAGES_WITHHELD"
CODE_TOKEN_UNRESOLVED = "PROTECTION_TOKEN_UNRESOLVED"
CODE_UNPROTECTED_VALUE = "PROTECTION_UNPROTECTED_VALUE_RETURNED"

WITHHELD_REASON_NO_TEXT_LAYER = "no_text_layer"
WITHHELD_REASON_UNVERIFIED = "unverified"
WITHHELD_REASON_UNTRUSTED_TEXT = "untrusted_text"

# Irregular plurals for ProtectionResult.notes().
_KIND_PLURAL_LABELS = {KIND_DOB: "dates of birth"}


def protection_mode(env=None) -> str:
    source = os.environ if env is None else env
    value = (source.get(MODE_ENV) or MODE_ENFORCE).strip().lower()
    return MODE_OFF if value == MODE_OFF else MODE_ENFORCE


def scanned_policy(env=None) -> str:
    """Scanned-page policy; pages without a text layer are withheld unless set to ``ocr``."""
    source = os.environ if env is None else env
    value = (source.get(SCANNED_ENV) or SCANNED_WITHHOLD).strip().lower()
    return SCANNED_OCR if value == SCANNED_OCR else SCANNED_WITHHOLD


def normalize_scanned_policy(value: object) -> str | None:
    """A per-run override, or ``None`` to use the configured policy."""
    text = str(value or "").strip().lower()
    return text if text in {SCANNED_OCR, SCANNED_WITHHOLD} else None


_OCR_RECOVERABLE_REASONS = (WITHHELD_REASON_NO_TEXT_LAYER, WITHHELD_REASON_UNTRUSTED_TEXT)
_OCR_RECOVERABLE_BLOCKS = (REASON_NO_TEXT_LAYER, REASON_MOSTLY_WITHHELD)


def ocr_approval_available(summary: Any) -> bool:
    """Whether an admin-approved OCR run could protect content this run withheld.

    True only for a run under the ``withhold`` policy that withheld scanned or
    untrusted pages, or blanked images, while local OCR is installed.
    Unreadable, encrypted or leaking documents never qualify.
    """
    if not isinstance(summary, dict) or summary.get("scanned_policy") != SCANNED_WITHHOLD:
        return False
    if not ocr_available():
        return False
    reasons = summary.get("withheld_reasons")
    reasons = reasons if isinstance(reasons, dict) else {}
    recoverable = any(reasons.get(reason) for reason in _OCR_RECOVERABLE_REASONS)
    images = summary.get("images_blanked")
    if isinstance(images, int) and images > 0:
        recoverable = True
    if summary.get("status") == STATUS_BLOCKED:
        return recoverable and summary.get("reason_code") in _OCR_RECOVERABLE_BLOCKS
    return recoverable and summary.get("status") == STATUS_PROTECTED


@dataclass
class ProtectionResult:
    status: str
    protected_bytes: bytes | None
    vault: IdentifierVault
    page_count: int = 0
    reason_code: str | None = None
    message: str = ""
    pages_withheld: tuple[int, ...] = ()
    withheld_reasons: dict[int, str] = field(default_factory=dict)
    ocr_pages: tuple[int, ...] = ()
    visual_verified_pages: tuple[int, ...] = ()
    images_blanked: int = 0
    low_confidence_detections: int = 0
    leak_rows: int = 0
    duration_ms: int = 0
    ocr_ms: int = 0
    verify_ms: int = 0
    ocr_workers: int = 0
    ocr_attempted: bool = False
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
                    f"Pages {_page_list(self.pages_withheld)} had content that could not be "
                    "protected or verified and were withheld from AI processing; review them "
                    "manually.",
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
        if self.images_blanked:
            found.append(
                ValidationFinding(
                    "WARNING",
                    CODE_IMAGES_WITHHELD,
                    "document.images",
                    None,
                    f"{self.images_blanked} embedded image region(s) were withheld from AI "
                    "processing; review them against the source document.",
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
        if self.vault.unvaulted_values:
            found.append(
                ValidationFinding(
                    "WARNING",
                    CODE_UNPROTECTED_VALUE,
                    "document.identifiers",
                    None,
                    f"The AI response contained {self.vault.unvaulted_values} identifier-like "
                    "value(s) that were not protected tokens; either the document contains an "
                    "identifier that was not detected or the AI produced one. Verify identifiers "
                    "against the document.",
                )
            )
        return tuple(found)

    def notes(self) -> list[str]:
        notes: list[str] = []
        if self.status == STATUS_BLOCKED:
            notes.append(self.message)
        elif self.status == STATUS_DISABLED:
            notes.append(
                "Identifier protection is disabled by configuration; the original document was sent to the AI provider."
            )
        else:
            counts = self.vault.kind_counts()
            parts = [
                f"{counts[kind]} {_KIND_PLURAL_LABELS.get(kind, _KIND_LABELS[kind] + 's') if counts[kind] != 1 else _KIND_LABELS[kind]}"
                for kind in (
                    KIND_POL,
                    KIND_VIN,
                    KIND_DL,
                    KIND_SSN,
                    KIND_EIN,
                    KIND_DOB,
                    KIND_PHONE,
                    KIND_EMAIL,
                    KIND_ID,
                )
                if counts[kind]
            ]
            if parts:
                notes.append(
                    "Identifier protection replaced "
                    + ", ".join(parts)
                    + " with tokens before AI processing."
                )
            else:
                notes.append("Identifier protection found no identifiers to replace.")
            if self.images_blanked:
                notes.append(
                    f"{self.images_blanked} embedded image(s) were blanked before AI processing."
                )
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
            "withheld_reasons": dict(Counter(self.withheld_reasons.values())),
            "ocr_pages": list(self.ocr_pages),
            "visual_verified_pages": len(self.visual_verified_pages),
            "images_blanked": self.images_blanked,
            "unresolved_tokens": self.vault.unresolved_tokens,
            "unvaulted_values": self.vault.unvaulted_values,
            "prompt_detections": self.vault.prompt_detections,
            "duration_ms": self.duration_ms,
            "ocr_ms": self.ocr_ms,
            "verify_ms": self.verify_ms,
            "ocr_workers": self.ocr_workers,
            "ocr_attempted": self.ocr_attempted,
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
    unvaulted = summary.get("unvaulted_values")
    vault.unvaulted_values = unvaulted if isinstance(unvaulted, int) and unvaulted > 0 else 0
    images_blanked = summary.get("images_blanked")
    result = ProtectionResult(
        status=str(summary.get("status") or STATUS_PROTECTED),
        protected_bytes=None,
        vault=vault,
        pages_withheld=tuple(
            int(p) for p in summary.get("pages_withheld") or [] if isinstance(p, int)
        ),
        ocr_pages=tuple(int(p) for p in summary.get("ocr_pages") or [] if isinstance(p, int)),
        images_blanked=images_blanked
        if isinstance(images_blanked, int) and images_blanked > 0
        else 0,
    )
    return result.findings()


def _page_list(pages: tuple[int, ...]) -> str:
    return ", ".join(str(page) for page in pages)


def _blocked(
    vault,
    page_count,
    reason,
    message,
    started,
    scanned,
    *,
    withheld_reasons=None,
    ocr_attempted=False,
) -> ProtectionResult:
    return ProtectionResult(
        status=STATUS_BLOCKED,
        protected_bytes=None,
        vault=vault,
        page_count=page_count,
        reason_code=reason,
        message=message,
        duration_ms=_elapsed_ms(started),
        scanned_policy=scanned,
        pages_withheld=tuple(sorted(withheld_reasons or {})),
        withheld_reasons=dict(withheld_reasons or {}),
        ocr_attempted=ocr_attempted,
    )


def _elapsed_ms(started: float) -> int:
    return max(0, round((time.perf_counter() - started) * 1000))


def _translated_rows(rows: list[TextRow], dx: float, dy: float, page_index: int) -> list[TextRow]:
    """Cached OCR rows shifted onto a repeated image's placement."""
    return [
        TextRow(
            page_index,
            row.text,
            tuple(
                (box[0] + dx, box[1] + dy, box[2] + dx, box[3] + dy) if box is not None else None
                for box in row.boxes
            ),
            row.source,
            row.vertical,
        )
        for row in rows
    ]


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


def _protect(
    file_bytes: bytes, vault: IdentifierVault, *, use_ocr: bool, scanned: str, started: float
) -> ProtectionResult:
    try:
        doc = pymupdf.open(stream=file_bytes, filetype="pdf")
    except Exception:
        return _blocked(
            vault,
            0,
            REASON_UNREADABLE,
            "The PDF could not be opened for identifier protection, so it was not sent to the AI provider.",
            started,
            scanned,
        )
    if doc.needs_pass:
        page_count = doc.page_count
        doc.close()
        return _blocked(
            vault,
            page_count,
            REASON_UNREADABLE,
            "The PDF is password protected; remove the password and upload it again.",
            started,
            scanned,
        )
    # Sparse exports can contain unreachable, invalid xref entries. Remove
    # unreachable objects before scrub walks the xref table; never skip scrub.
    cleaned = doc.tobytes(garbage=4, deflate=True)
    doc.close()
    doc = pymupdf.open(stream=cleaned, filetype="pdf")
    page_count = doc.page_count
    bake_ok = True
    try:
        doc.bake(annots=True, widgets=True)
    except Exception:
        # Older forms may not bake; widgets and the AcroForm tree are stripped
        # explicitly by strip_side_channels instead.
        bake_ok = False

    plans: list[_PagePlan] = []
    for index in range(page_count):
        # Rendering uses displayed coordinates while PDF redactions use page
        # coordinates. Flatten /Rotate first while preserving the appearance.
        doc[index].remove_rotation()
        plan = _plan_page(doc[index], index, use_ocr=use_ocr)
        if use_ocr and plan.risk_reasons & {"type3_font", "glyph_vectors", "clipped_image"}:
            trusted_native = (
                plan.rows
                if plan.risk_reasons & {"glyph_vectors", "clipped_image"}
                and not plan.risk_reasons & {"type3_font", "unmapped_glyphs"}
                else []
            )
            rasterize_untrusted_page(doc, index)
            plan = _plan_page(doc[index], index, use_ocr=True)
            if trusted_native:
                plan.rows.extend(trusted_native)
                plan.native_on_raster = True
        plans.append(plan)

    withheld_reasons = {
        index + 1: plan.withhold_reason or WITHHELD_REASON_NO_TEXT_LAYER
        for index, plan in enumerate(plans)
        if plan.withheld
    }
    withheld = tuple(sorted(withheld_reasons))
    if page_count and len(withheld) * 2 > page_count:
        if scanned == SCANNED_WITHHOLD and ocr_available():
            next_step = (
                "Upload the digitally generated PDF, or ask an admin to approve OCR for this "
                "document."
            )
            ocr_note = "scanned pages are not sent to the AI provider without admin approval"
        else:
            next_step = "Upload a digitally generated copy or enter the policy manually."
            ocr_note = (
                "OCR is disabled by configuration"
                if scanned == SCANNED_WITHHOLD
                else "the OCR component is not installed"
            )
        reason = REASON_NO_TEXT_LAYER if len(withheld) == page_count else REASON_MOSTLY_WITHHELD
        doc.close()
        return _blocked(
            vault,
            page_count,
            reason,
            f"{len(withheld)} of {page_count} pages are scanned images without a machine-readable "
            f"text layer and {ocr_note}, so identifiers on those pages cannot be protected. The "
            f"document was not sent to the AI provider. {next_step}",
            started,
            scanned,
            withheld_reasons=withheld_reasons,
        )

    # Rendering must stay on this thread (PyMuPDF is not thread-safe);
    # recognition runs on a worker pool.  A repeated image (a per-page logo)
    # is recognised once and its rows translated onto each placement.
    ocr_started = time.perf_counter()
    image_ocr_cache: dict[tuple, tuple[pymupdf.Rect, list[TextRow]]] = {}
    queued_keys: dict[tuple, list[tuple[int, int, pymupdf.Rect]]] = {}
    region_rows: dict[tuple[int, int], list[TextRow]] = {}
    jobs = []
    job_keys = []
    for index, (page, plan) in enumerate(zip(doc, plans)):
        for region_index, (region, key) in enumerate(zip(plan.ocr_regions, plan.ocr_cache_keys)):
            job = render_region(page, region, index)
            if job is None:
                region_rows[(index, region_index)] = []
                continue
            if key is not None:
                key = (
                    key,
                    tuple(int(v) for v in job.image.shape),
                    hashlib.sha256(np.ascontiguousarray(job.image)).digest(),
                )
                if key in queued_keys:
                    queued_keys[key].append((index, region_index, region))
                    continue
            jobs.append((index, region_index, job))
            job_keys.append((key, region))
            if key is not None:
                queued_keys[key] = []
    for (index, region_index, _job), (key, region), rows in zip(
        jobs, job_keys, recognize_many([job for _index, _rindex, job in jobs])
    ):
        plans[index].rows.extend(rows)
        region_rows[(index, region_index)] = rows
        if key is not None:
            image_ocr_cache.setdefault(key, (region, rows))
    # Repeated placements reuse the recognised rows, shifted by their delta.
    for key, waiters in queued_keys.items():
        base_rect, base_rows = image_ocr_cache[key]
        for index, region_index, region in waiters:
            translated = _translated_rows(
                base_rows, region.x0 - base_rect.x0, region.y0 - base_rect.y0, index
            )
            plans[index].rows.extend(translated)
            region_rows[(index, region_index)] = translated
    ocr_ms = _elapsed_ms(ocr_started)
    ocr_attempted = any(plan.ocr_regions for plan in plans)

    for index, plan in enumerate(plans):
        for region_index, (region, required) in enumerate(zip(plan.ocr_regions, plan.ocr_required)):
            rows = region_rows.get((index, region_index))
            if rows:
                continue
            if required:
                plan.withheld = True
                plan.withhold_reason = "ocr_unreadable"
                withheld_reasons[index + 1] = "ocr_unreadable"
                break
            plan.blank_rects.append(pymupdf.Rect(region))
    withheld = tuple(sorted(withheld_reasons))
    if page_count and len(withheld) * 2 > page_count:
        doc.close()
        return _blocked(
            vault,
            page_count,
            REASON_MOSTLY_WITHHELD,
            "Required page content could not be read locally; the document was not sent to the AI provider.",
            started,
            scanned,
            withheld_reasons=withheld_reasons,
            ocr_attempted=ocr_attempted,
        )

    for plan in plans:
        # Column detection walks rows top to bottom, so native and OCR rows
        # must share one vertical order.
        plan.rows.sort(key=lambda row: (row.y_range or (0.0, 0.0))[0])
        plan.detections = detect_classified(plan.rows, plan.claims)
        reconcile_ocr_detections(plan)
        if any(detection.source == "ocr" for detection in plan.detections):
            plan.risk_reasons.add("ocr_detection")

    # Token order is deterministic (page, row, column) so a re-run of the same
    # bytes issues identical tokens and can reuse a live provider cache.
    # Classified values are swept across every page before the recall-favoring
    # heuristics run, so a repeated policy number keeps its POL token.
    for plan in plans:
        for detection in plan.detections:
            vault.token_for(detection.kind, detection.value, detection.source)
    combined = vault.combined_pattern()
    for plan in plans:
        if combined is not None:
            plan.detections.extend(
                sweep_values(plan.rows, combined, plan.claims, kind_for=vault.kind_for_value)
            )
        for detection in detect_generic(plan.rows, plan.claims):
            plan.detections.append(detection)
            vault.token_for(detection.kind, detection.value, detection.source)
    # Values found by the heuristics can recur on pages the heuristics did not
    # cover (a license number repeated on the declarations page), so sweep once
    # more with the complete vault.
    combined = vault.combined_pattern()
    for plan in plans:
        if combined is not None:
            plan.detections.extend(
                sweep_values(plan.rows, combined, plan.claims, kind_for=vault.kind_for_value)
            )
        plan.detections.sort(key=lambda d: (d.row_index, d.start))
        reconcile_ocr_detections(plan)
    if combined is not None:
        for index, (page, plan) in enumerate(zip(doc, plans)):
            if plan.withheld:
                continue
            sweep_native_line_rows(
                plan, native_line_rows(page, index), combined, kind_for=vault.kind_for_value
            )
            plan.detections.sort(key=lambda d: (d.row_index, d.start))
    low_confidence = sum(
        1
        for plan in plans
        for detection in plan.detections
        if detection.confidence == CONFIDENCE_LOW
    )
    images_blanked = sum(len(plan.blank_rects) for plan in plans)
    # A logo or signature image that OCR scanned without finding an identifier
    # does not make the result depend on OCR.
    ocr_pages = tuple(index + 1 for index, plan in enumerate(plans) if plan.relied_on_ocr())

    for page, plan in zip(doc, plans):
        _redact_page(page, plan, vault)
    strip_side_channels(doc, bake_ok)
    protected = doc.tobytes(garbage=3, deflate=True)
    doc.close()

    verify_started = time.perf_counter()
    report = verify_document(protected, plans, vault)
    if report.document_leak:
        return _blocked(
            vault,
            page_count,
            REASON_VERIFY_FAILED,
            "Identifier protection could not verify that every protected value was removed, so the "
            "document was not sent to the AI provider. Enter the policy manually or upload a different export.",
            started,
            scanned,
        )
    if report.leak_pages:
        # A page that cannot be verified is withheld; the rest of the document
        # still goes through.
        for index in report.leak_pages:
            withheld_reasons[index + 1] = WITHHELD_REASON_UNVERIFIED
        withheld = tuple(sorted(withheld_reasons))
        reopened = pymupdf.open(stream=protected, filetype="pdf")
        for index in report.leak_pages:
            withhold_page(reopened[index], UNVERIFIED_PAGE_NOTICE)
        reserialized = reopened.tobytes(garbage=3, deflate=True)
        reopened.close()
        residual_pages, residual_document = text_and_xref_leaks(
            reserialized, vault.combined_pattern()
        )
        if residual_pages or residual_document:
            return _blocked(
                vault,
                page_count,
                REASON_VERIFY_FAILED,
                "Identifier protection could not verify that every protected value was removed, so the "
                "document was not sent to the AI provider. Enter the policy manually or upload a different export.",
                started,
                scanned,
            )
        protected = reserialized
        if page_count and len(withheld) * 2 > page_count:
            return _blocked(
                vault,
                page_count,
                REASON_MOSTLY_WITHHELD,
                f"{len(withheld)} of {page_count} pages could not be protected or verified, so the "
                "document was not sent to the AI provider. Upload a digitally generated copy or enter "
                "the policy manually.",
                started,
                scanned,
                withheld_reasons=withheld_reasons,
            )
    verify_ms = _elapsed_ms(verify_started)
    return ProtectionResult(
        status=STATUS_PROTECTED,
        protected_bytes=protected,
        vault=vault,
        page_count=page_count,
        pages_withheld=withheld,
        withheld_reasons=withheld_reasons,
        ocr_pages=ocr_pages,
        visual_verified_pages=report.visual_pages,
        images_blanked=images_blanked,
        low_confidence_detections=low_confidence,
        duration_ms=_elapsed_ms(started),
        ocr_ms=ocr_ms,
        verify_ms=verify_ms,
        ocr_workers=ocr_workers() if use_ocr else 0,
        ocr_attempted=ocr_attempted,
        scanned_policy=scanned,
    )


__all__ = [
    "CODE_IMAGES_WITHHELD",
    "CODE_OCR_USED",
    "CODE_PAGES_WITHHELD",
    "CODE_TOKEN_UNRESOLVED",
    "CODE_UNPROTECTED_VALUE",
    "MODE_ENFORCE",
    "MODE_OFF",
    "PROTECTED_TOKEN_NOTICE",
    "SCANNED_OCR",
    "SCANNED_WITHHOLD",
    "STATUS_BLOCKED",
    "STATUS_DISABLED",
    "STATUS_PROTECTED",
    "TOKEN_RE",
    "UNVERIFIED_PAGE_NOTICE",
    "WITHHELD_PAGE_NOTICE",
    "IdentifierVault",
    "ProtectedProvider",
    "ProtectionResult",
    "findings_from_summary",
    "native_rows",
    "normalize_scanned_policy",
    "ocr_approval_available",
    "protect_document",
    "protection_mode",
    "scanned_policy",
]
