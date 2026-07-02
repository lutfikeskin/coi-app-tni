"""Framework-neutral extraction run audit and telemetry helpers."""

from __future__ import annotations

import hashlib

from sqlalchemy.orm import Session

from core.audit import AuditActor, AuditService
from core.telemetry import TelemetryService, log_event, new_correlation_id


class ExtractionRunService:
    """Application service for extraction lifecycle audit and telemetry."""

    def __init__(self, session: Session, actor: AuditActor | None = None):
        self.session = session
        self.actor = actor

    @staticmethod
    def new_correlation_id(prefix: str) -> str:
        return new_correlation_id(prefix)

    @staticmethod
    def _document_hash(content: bytes) -> str:
        return hashlib.sha256(content).hexdigest()[:16]

    def record_audit(
        self,
        action: str,
        outcome: str,
        *,
        correlation_id: str,
        content: bytes,
        metadata: dict | None = None,
    ) -> None:
        document_hash = self._document_hash(content)
        AuditService(self.session).record(
            action,
            category="extraction",
            outcome=outcome,
            actor=self.actor,
            correlation_id=correlation_id,
            object_type="document",
            object_id=document_hash,
            metadata={"document_hash": document_hash, **(metadata or {})},
        )

    def record_started(
        self,
        *,
        correlation_id: str,
        content: bytes,
        metadata: dict | None = None,
    ) -> None:
        self.record_audit(
            "extraction.started",
            "started",
            correlation_id=correlation_id,
            content=content,
            metadata=metadata,
        )

    def record_completed(
        self,
        *,
        correlation_id: str,
        content: bytes,
        source: str = "",
        cache_hit: bool = False,
        metadata: dict | None = None,
    ) -> None:
        self.record_audit(
            "extraction.cache_hit" if cache_hit else "extraction.completed",
            "success",
            correlation_id=correlation_id,
            content=content,
            metadata={"source": source, "cache_hit": cache_hit, **(metadata or {})},
        )

    def record_failed(
        self,
        *,
        correlation_id: str,
        content: bytes,
        error_class: str = "",
        metadata: dict | None = None,
    ) -> None:
        self.record_audit(
            "extraction.failed",
            "failure",
            correlation_id=correlation_id,
            content=content,
            metadata={"error_class": error_class, **(metadata or {})},
        )

    def record_batch_event(
        self,
        event_name: str,
        *,
        correlation_id: str,
        status: str,
        duration_ms: int | None = None,
        count_value: int | None = None,
        metadata: dict | None = None,
        category: str = "batch",
    ) -> None:
        TelemetryService(self.session).record_event(
            event_name,
            category=category,
            status=status,
            correlation_id=correlation_id,
            duration_ms=duration_ms,
            count_value=count_value,
            metadata=metadata or {},
        )
        log_event(
            event_name,
            correlation_id=correlation_id,
            status=status,
            duration_ms=duration_ms,
            metadata=metadata or {},
        )

    def record_batch_started(
        self,
        *,
        correlation_id: str,
        metadata: dict | None = None,
    ) -> None:
        self.record_batch_event(
            "extraction_batch_started",
            correlation_id=correlation_id,
            status="started",
            metadata=metadata,
        )

    def record_batch_summary(
        self,
        *,
        correlation_id: str,
        duration_ms: int,
        count_value: int,
        metadata: dict | None = None,
    ) -> None:
        self.record_batch_event(
            "extraction_batch_summary",
            correlation_id=correlation_id,
            status="success",
            duration_ms=duration_ms,
            count_value=count_value,
            metadata=metadata,
        )
