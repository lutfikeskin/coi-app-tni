"""Telemetry-backed extraction run outcomes and return tuples."""

import time
from dataclasses import dataclass
from typing import Callable, Optional

from core.document_taxonomy import DOCUMENT_TYPES
from core.telemetry import persist_event, short_hash

from .extraction_types import ExtractionContext, NON_EXTRACTABLE_MESSAGES
from .pdf_ops import PdfProcessor
from .strategy import strategy_event_metadata


@dataclass(frozen=True)
class PipelineReturn:
    data: Optional[dict]
    usage: Optional[dict]
    error: Optional[str]


def record_duration(ctx: ExtractionContext, started_at: float) -> int:
    duration_ms = int((time.perf_counter() - started_at) * 1000)
    ctx.usage_metadata["duration_ms"] = duration_ms
    return duration_ms


def persist_extraction_event(
    session,
    ctx: ExtractionContext,
    started_at: float,
    *,
    event_name: str,
    status: str,
    level: str = "info",
    metadata: Optional[dict] = None,
    message: Optional[str] = None,
) -> int:
    duration_ms = record_duration(ctx, started_at)
    persist_event(
        session,
        event_name,
        category="extraction",
        correlation_id=ctx.correlation_id,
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
    session, cached_result, ctx: ExtractionContext, page_count: int, started_at: float
) -> PipelineReturn:
    if isinstance(cached_result, dict):
        cached_result.setdefault("variant_status", "known")
    ctx.usage_metadata["source"] = "cache"
    duration_ms = record_duration(ctx, started_at)
    persist_event(
        session,
        "extraction_completed",
        category="extraction",
        correlation_id=ctx.correlation_id,
        status="cache_hit",
        duration_ms=duration_ms,
        metadata={
            "file_hash": short_hash(ctx.file_hash, length=12),
            "page_count": page_count,
            "source": "cache",
            "variant_status": cached_result.get("variant_status", "known")
            if isinstance(cached_result, dict)
            else "known",
            **strategy_event_metadata(ctx.usage_metadata),
        },
    )
    return PipelineReturn(
        data=cached_result,
        usage={"source": "cache", "cost": 0, "correlation_id": ctx.correlation_id},
        error=None,
    )


def non_extractable_outcome(
    session,
    ctx: ExtractionContext,
    processor: PdfProcessor,
    started_at: float,
    track_variant_fn: Callable[[PdfProcessor, ExtractionContext], str],
) -> PipelineReturn:
    doc_type = ctx.classification.get("document_type", "unknown")
    doc_meta = DOCUMENT_TYPES.get(doc_type, DOCUMENT_TYPES["unknown"])
    ctx.variant_status = track_variant_fn(processor, ctx)
    duration_ms = record_duration(ctx, started_at)
    non_extractable_result = {
        "document_type": doc_type,
        "extractable": False,
        "message": NON_EXTRACTABLE_MESSAGES.get(
            doc_type,
            f"{doc_meta.get('display', 'This document type')} is not extractable.",
        ),
        "classification": ctx.classification,
        "variant_status": ctx.variant_status,
    }
    persist_event(
        session,
        "extraction_completed",
        category="extraction",
        correlation_id=ctx.correlation_id,
        status="non_extractable",
        duration_ms=duration_ms,
        metadata={
            "file_hash": short_hash(ctx.file_hash, length=12),
            "document_type": doc_type,
            "policy_type": ctx.policy_type,
            "variant_status": ctx.variant_status,
            **strategy_event_metadata(ctx.usage_metadata),
        },
    )
    return PipelineReturn(
        data=non_extractable_result, usage=ctx.usage_metadata, error=None
    )


def protection_blocked_outcome(
    session,
    ctx: ExtractionContext,
    started_at: float,
    protection_summary: dict,
) -> PipelineReturn:
    """Document withheld from the provider because identifiers could not be protected."""
    message = " ".join(protection_summary.get("notes") or []) or (
        "The document could not be protected before AI processing and was not sent."
    )
    ctx.classification = {
        "document_type": "unknown",
        "policy_type": "unknown",
        "confidence": "unknown",
        "signals": ["identifier_protection_blocked"],
    }
    duration_ms = record_duration(ctx, started_at)
    result = {
        "document_type": "unknown",
        "extractable": False,
        "message": message,
        "classification": ctx.classification,
        "variant_status": ctx.variant_status,
        "identifier_protection": protection_summary,
    }
    persist_event(
        session,
        "extraction_completed",
        category="extraction",
        correlation_id=ctx.correlation_id,
        status="protection_blocked",
        duration_ms=duration_ms,
        metadata={
            "file_hash": short_hash(ctx.file_hash, length=12),
            "reason_code": protection_summary.get("reason_code"),
            "page_count": protection_summary.get("page_count"),
            "pages_withheld": len(protection_summary.get("pages_withheld") or []),
            **strategy_event_metadata(ctx.usage_metadata),
        },
    )
    return PipelineReturn(data=result, usage=ctx.usage_metadata, error=None)


def parse_error_outcome(
    session, ctx: ExtractionContext, started_at: float
) -> PipelineReturn:
    persist_extraction_event(
        session,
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
    return PipelineReturn(
        data=None, usage=ctx.usage_metadata, error="Extraction Parse Error"
    )


def unknown_policy_outcome(
    session, ctx: ExtractionContext, started_at: float
) -> PipelineReturn:
    persist_extraction_event(
        session,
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
    session, ctx: ExtractionContext, started_at: float, exc: Exception
) -> PipelineReturn:
    persist_extraction_event(
        session,
        ctx,
        started_at,
        event_name="extraction_failed",
        status="exception",
        level="error",
        message=str(exc),
        metadata={
            "document_type": ctx.classification.get("document_type", "unknown"),
            "policy_type": ctx.policy_type,
        },
    )
    return PipelineReturn(
        data=None, usage=None, error=f"Extraction Error: {str(exc)}"
    )


def success_outcome(
    session,
    ctx: ExtractionContext,
    started_at: float,
    final_result: dict,
) -> PipelineReturn:
    ctx.usage_metadata["source"] = "api"
    duration_ms = record_duration(ctx, started_at)
    persist_event(
        session,
        "extraction_completed",
        category="extraction",
        correlation_id=ctx.correlation_id,
        status="success",
        duration_ms=duration_ms,
        metadata={
            "file_hash": short_hash(ctx.file_hash, length=12),
            "document_type": ctx.classification.get("document_type", "unknown"),
            "policy_type": ctx.policy_type,
            "confidence": ctx.confidence,
            "variant_status": ctx.variant_status,
            "source": "api",
            **strategy_event_metadata(ctx.usage_metadata),
        },
    )
    return PipelineReturn(data=final_result, usage=ctx.usage_metadata, error=None)
