"""Observer-backed extraction run outcomes and return tuples."""

import time
from dataclasses import dataclass

from policyextract._redaction import error_summary, short_hash
from policyextract.hooks import RunObserver
from policyextract.pdf.ops import PdfProcessor
from policyextract.taxonomy import DOCUMENT_TYPES

from .extraction_types import NON_EXTRACTABLE_MESSAGES, ExtractionContext
from .strategy import strategy_event_metadata


@dataclass(frozen=True)
class PipelineReturn:
    data: dict | None
    usage: dict | None
    error: str | None


def record_duration(ctx: ExtractionContext, started_at: float) -> int:
    duration_ms = int((time.perf_counter() - started_at) * 1000)
    ctx.usage_metadata["duration_ms"] = duration_ms
    return duration_ms


def persist_extraction_event(
    observer: RunObserver,
    ctx: ExtractionContext,
    started_at: float,
    *,
    event_name: str,
    status: str,
    level: str = "info",
    metadata: dict | None = None,
    message: str | None = None,
) -> int:
    duration_ms = record_duration(ctx, started_at)
    observer.event(
        ctx.run_handle,
        event_name,
        status=status,
        duration_ms=duration_ms,
        level=level,
        message=message,
        metadata={
            "file_hash": short_hash(ctx.file_hash, length=12),
            **strategy_event_metadata(ctx.usage_metadata),
            **(metadata or {}),
        },
    )
    return duration_ms


def cache_hit_outcome(
    observer: RunObserver, cached_result, ctx: ExtractionContext, page_count: int, started_at: float
) -> PipelineReturn:
    ctx.usage_metadata["source"] = "cache"
    duration_ms = record_duration(ctx, started_at)
    observer.event(
        ctx.run_handle,
        "extraction_completed",
        status="cache_hit",
        duration_ms=duration_ms,
        metadata={
            "file_hash": short_hash(ctx.file_hash, length=12),
            "page_count": page_count,
            "source": "cache",
            **strategy_event_metadata(ctx.usage_metadata),
        },
    )
    return PipelineReturn(
        data=cached_result,
        usage={"source": "cache", "cost": 0, "correlation_id": ctx.correlation_id},
        error=None,
    )


def non_extractable_outcome(
    observer: RunObserver,
    ctx: ExtractionContext,
    processor: PdfProcessor,
    started_at: float,
) -> PipelineReturn:
    doc_type = ctx.classification.get("document_type", "unknown")
    doc_meta = DOCUMENT_TYPES.get(doc_type, DOCUMENT_TYPES["unknown"])
    duration_ms = record_duration(ctx, started_at)
    non_extractable_result = {
        "document_type": doc_type,
        "extractable": False,
        "message": NON_EXTRACTABLE_MESSAGES.get(
            doc_type,
            f"{doc_meta.get('display', 'This document type')} is not extractable.",
        ),
        "classification": ctx.classification,
    }
    observer.event(
        ctx.run_handle,
        "extraction_completed",
        status="non_extractable",
        duration_ms=duration_ms,
        metadata={
            "file_hash": short_hash(ctx.file_hash, length=12),
            "document_type": doc_type,
            "policy_type": ctx.policy_type,
            **strategy_event_metadata(ctx.usage_metadata),
        },
    )
    return PipelineReturn(data=non_extractable_result, usage=ctx.usage_metadata, error=None)


def parse_error_outcome(
    observer: RunObserver, ctx: ExtractionContext, started_at: float
) -> PipelineReturn:
    persist_extraction_event(
        observer,
        ctx,
        started_at,
        event_name="extraction_failed",
        status="parse_error",
        level="error",
        metadata={
            "document_type": ctx.classification.get("document_type", "unknown"),
            "policy_type": ctx.policy_type,
        },
    )
    return PipelineReturn(data=None, usage=ctx.usage_metadata, error="Extraction Parse Error")


def unknown_policy_outcome(
    observer: RunObserver, ctx: ExtractionContext, started_at: float
) -> PipelineReturn:
    persist_extraction_event(
        observer,
        ctx,
        started_at,
        event_name="extraction_failed",
        status="unknown_policy_type",
        level="warning",
        metadata={
            "document_type": ctx.classification.get("document_type", "unknown"),
            "confidence": ctx.confidence,
        },
    )
    return PipelineReturn(data=None, usage=None, error="Unknown Policy Type")


def exception_outcome(
    observer: RunObserver, ctx: ExtractionContext, started_at: float, exc: Exception
) -> PipelineReturn:
    persist_extraction_event(
        observer,
        ctx,
        started_at,
        event_name="extraction_failed",
        status="exception",
        level="error",
        # Exception text (provider SDK, database) can quote document values;
        # admins see this event, so keep only the class and status code.
        message=error_summary(exc),
        metadata={
            "document_type": ctx.classification.get("document_type", "unknown"),
            "policy_type": ctx.policy_type,
        },
    )
    return PipelineReturn(data=None, usage=None, error=f"Extraction Error: {error_summary(exc)}")


def success_outcome(
    observer: RunObserver,
    ctx: ExtractionContext,
    started_at: float,
    final_result: dict,
) -> PipelineReturn:
    ctx.usage_metadata["source"] = "api"
    duration_ms = record_duration(ctx, started_at)
    observer.event(
        ctx.run_handle,
        "extraction_completed",
        status="success",
        duration_ms=duration_ms,
        metadata={
            "file_hash": short_hash(ctx.file_hash, length=12),
            "document_type": ctx.classification.get("document_type", "unknown"),
            "policy_type": ctx.policy_type,
            "confidence": ctx.confidence,
            "source": "api",
            **strategy_event_metadata(ctx.usage_metadata),
        },
    )
    return PipelineReturn(data=final_result, usage=ctx.usage_metadata, error=None)
