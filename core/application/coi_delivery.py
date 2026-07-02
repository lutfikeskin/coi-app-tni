"""Application service for COI delivery audit and telemetry side effects."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from core.audit import AuditActor, AuditService
from core.coi_draft_operations import COIDraftOperationResult, validate_recipients
from core.gmail_service import GmailDraftError
from core.telemetry import TelemetryService, log_event, new_correlation_id


class COIDeliveryService:
    """Records COI download, Gmail draft, and bulk delivery audit/telemetry events."""

    GmailDraftError = GmailDraftError

    def __init__(self, session: Session, actor: AuditActor | None = None) -> None:
        self.session = session
        self.actor = actor

    @staticmethod
    def new_correlation_id(prefix: str) -> str:
        return new_correlation_id(prefix)

    def record_coi_audit(
        self,
        action: str,
        outcome: str,
        *,
        policy_id: int,
        correlation_id: str | None = None,
        metadata: dict | None = None,
    ) -> None:
        AuditService(self.session).record(
            action,
            category="coi",
            outcome=outcome,
            actor=self.actor,
            correlation_id=correlation_id,
            object_type="policy",
            object_id=policy_id,
            metadata=metadata,
        )

    def record_gmail_draft_audit(self, event_data: dict[str, Any]) -> None:
        status = event_data.get("status")
        audit_action = {
            "failure": "gmail.draft_failed",
            "ambiguous": "gmail.draft_ambiguous",
        }.get(status, "gmail.draft_created")
        AuditService(self.session).record(
            audit_action,
            category="gmail",
            outcome=event_data.get("status") or "unknown",
            actor=self.actor,
            correlation_id=event_data.get("correlation_id"),
            object_type=event_data.get("object_type"),
            object_id=event_data.get("object_id"),
            metadata={
                "source": "gmail_api",
                "operation_id": (event_data.get("metadata") or {}).get("operation_id"),
                "attempt_count": (event_data.get("metadata") or {}).get("attempt_count"),
            },
        )

    def record_telemetry(self, event_name: str, **event_data: Any) -> None:
        TelemetryService(self.session).record_event(event_name, **event_data)

    def record_telemetry_with_log(self, event_name: str, *, log_level: str = "info", **event_data: Any) -> None:
        self.record_telemetry(event_name, **event_data)
        log_event(
            event_name,
            correlation_id=event_data.get("correlation_id"),
            status=event_data.get("status"),
            duration_ms=event_data.get("duration_ms"),
            level=log_level,
            metadata=event_data.get("metadata") or {},
        )

    def record_gmail_draft_event(self, event_name: str, **event_data: Any) -> None:
        self.record_telemetry(event_name, **event_data)
        self.record_gmail_draft_audit(event_data)

    def record_bulk_draft_outcome(
        self,
        *,
        policy_id: int,
        batch_uuid: str,
        results,
        duration_ms: int,
        correlation_id: str,
        status: str,
        metadata: dict[str, Any],
    ) -> None:
        audit_metadata = {key: value for key, value in metadata.items() if key != "batch_id"}
        self.record_telemetry(
            "gmail_coi_bulk_drafts_created",
            category="gmail",
            status=status,
            correlation_id=correlation_id,
            object_type="policy",
            object_id=policy_id,
            duration_ms=duration_ms,
            count_value=metadata.get("succeeded_count"),
            metadata=metadata,
        )
        self.record_coi_audit(
            "coi.gmail_drafts_bulk_created",
            status,
            policy_id=policy_id,
            correlation_id=correlation_id,
            metadata=audit_metadata,
        )
        log_event(
            "gmail_coi_bulk_drafts_created",
            correlation_id=correlation_id,
            status=status,
            duration_ms=duration_ms,
            level="error" if status == "failure" else "info",
            metadata={"policy_id": policy_id, **metadata},
        )

    def record_bulk_generation_outcome(
        self,
        *,
        policy_id: int,
        correlation_id: str,
        status: str,
        duration_ms: int,
        metadata: dict[str, Any],
    ) -> None:
        self.record_coi_audit(
            "coi.generated_bulk",
            status,
            policy_id=policy_id,
            correlation_id=correlation_id,
            metadata=metadata,
        )
        log_event(
            "coi_generated_bulk",
            correlation_id=correlation_id,
            status=status,
            duration_ms=duration_ms,
            level="error" if status == "failure" else "info",
            metadata={"policy_id": policy_id, **metadata},
        )
