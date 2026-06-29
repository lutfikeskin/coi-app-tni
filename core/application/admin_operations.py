"""Shared admin audit, telemetry, and log side effects."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from core.audit import AuditActor, AuditService
from core.telemetry import TelemetryService, log_event


def record_admin_operation(
    session: Session,
    *,
    audit: AuditService,
    telemetry: TelemetryService,
    actor: AuditActor | None,
    audit_action: str | None = None,
    audit_outcome: str = "success",
    audit_metadata: dict[str, Any] | None = None,
    event_name: str | None = None,
    event_status: str = "success",
    event_message: str | None = None,
    event_count: int | None = None,
    event_metadata: dict[str, Any] | None = None,
    log_name: str | None = None,
    log_level: str = "info",
    log_status: str = "success",
    log_message: str | None = None,
    log_metadata: dict[str, Any] | None = None,
    object_type: str = "backup",
    object_id: str = "application",
) -> None:
    if audit_action:
        audit.record(
            audit_action,
            category="admin",
            outcome=audit_outcome,
            actor=actor,
            object_type=object_type,
            object_id=object_id,
            metadata=audit_metadata,
        )
    if event_name:
        telemetry.record_event(
            event_name,
            category="admin",
            status=event_status,
            message=event_message,
            count_value=event_count,
            metadata=event_metadata,
        )
    if log_name:
        log_event(
            log_name,
            level=log_level,
            status=log_status,
            message=log_message,
            metadata=log_metadata,
        )
