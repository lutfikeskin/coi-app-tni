"""Ephemeral, log-only observation of the local document-core processor."""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass
from typing import Callable, Literal

from core.document_intelligence_contracts import (
    DocumentRepresentation,
    SourceDocument,
    SourceDocumentInput,
)
from core.telemetry import log_event
from modules.extraction.document_core_processor import process_document_core
from modules.extraction.pdf_ops import PdfProcessor


DOCUMENT_CORE_PROCESSING_FAILED = "document_core_processing_failed"
_ShadowStatus = Literal["success", "failure"]
_Comparison = Literal["match", "mismatch"]


@dataclass(frozen=True)
class DocumentCoreShadowOutcome:
    """Safe aggregate result of one post-baseline document-core observation."""

    status: _ShadowStatus
    duration_ms: int
    baseline_native_page_count: int | None = None
    document_core_page_count: int | None = None
    page_count_comparison: _Comparison | None = None
    processor_name: str | None = None
    processor_version: str | None = None
    configuration_fingerprint: str | None = None
    failure_code: str | None = None


def observe_document_core_shadow(
    file_bytes: bytes,
    *,
    process: Callable[[SourceDocumentInput], DocumentRepresentation] = process_document_core,
    emit: Callable[..., object] = log_event,
) -> DocumentCoreShadowOutcome:
    """Observe local document-core processing without changing baseline output.

    This function has no session, transaction, persistence, provider, OCR, or retry
    dependency. It deliberately contains both processing and log failures so callers
    can always return the original Gemini baseline tuple.
    """

    started = time.perf_counter()
    try:
        baseline_native_page_count = PdfProcessor(file_bytes).get_page_count()
        source = SourceDocument(sha256=hashlib.sha256(file_bytes).hexdigest())
        representation = process(SourceDocumentInput(source=source, content=file_bytes))
        processor = representation.processor
        if processor is None:
            raise ValueError("document-core processor identity is required")
        document_core_page_count = len(representation.pages)
        comparison: _Comparison = (
            "match"
            if baseline_native_page_count == document_core_page_count
            else "mismatch"
        )
        outcome = DocumentCoreShadowOutcome(
            status="success",
            duration_ms=_elapsed_ms(started),
            baseline_native_page_count=baseline_native_page_count,
            document_core_page_count=document_core_page_count,
            page_count_comparison=comparison,
            processor_name=processor.implementation_name,
            processor_version=processor.implementation_version,
            configuration_fingerprint=processor.configuration_fingerprint,
        )
    except Exception:
        outcome = DocumentCoreShadowOutcome(
            status="failure",
            duration_ms=_elapsed_ms(started),
            failure_code=DOCUMENT_CORE_PROCESSING_FAILED,
        )

    _emit_outcome(outcome, emit)
    return outcome


def _elapsed_ms(started: float) -> int:
    return max(0, int((time.perf_counter() - started) * 1000))


def _emit_outcome(
    outcome: DocumentCoreShadowOutcome,
    emit: Callable[..., object],
) -> None:
    """Emit a fixed allowlist only; telemetry availability cannot affect callers."""

    if outcome.status == "success":
        metadata = {
            "mode": "shadow",
            "field_comparison": "unavailable",
            "baseline_native_page_count": outcome.baseline_native_page_count,
            "document_core_page_count": outcome.document_core_page_count,
            "page_count_comparison": outcome.page_count_comparison,
            "processor_name": outcome.processor_name,
            "processor_version": outcome.processor_version,
            "configuration_fingerprint": outcome.configuration_fingerprint,
            "provider_call_count": 0,
            "retry_count": 0,
            "estimated_cost_usd": 0.0,
        }
    else:
        metadata = {
            "mode": "shadow",
            "failure_code": DOCUMENT_CORE_PROCESSING_FAILED,
        }
    try:
        emit(
            "document_core_shadow_observed",
            status=outcome.status,
            duration_ms=outcome.duration_ms,
            metadata=metadata,
        )
    except Exception:
        pass
