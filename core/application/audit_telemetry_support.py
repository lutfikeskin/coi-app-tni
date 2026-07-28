"""Shared audit and telemetry side-effect helpers for application services."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from core.audit import AuditActor, AuditService
from core.telemetry import TelemetryService, log_event


def record_audit(
    session: Session,
    action: str,
    *,
    category: str,
    outcome: str,
    actor: AuditActor | None = None,
    correlation_id: str | None = None,
    object_type: str | None = None,
    object_id: str | int | None = None,
    metadata: dict | None = None,
    commit: bool = True,
) -> None:
    AuditService(session).record(
        action,
        category=category,
        outcome=outcome,
        actor=actor,
        correlation_id=correlation_id,
        object_type=object_type,
        object_id=object_id,
        metadata=metadata,
        commit=commit,
    )


def record_telemetry_with_log(
    session: Session,
    event_name: str,
    *,
    log_level: str = "info",
    commit: bool = True,
    **event_data: Any,
) -> None:
    TelemetryService(session).record_event(event_name, commit=commit, **event_data)
    log_event(
        event_name,
        correlation_id=event_data.get("correlation_id"),
        status=event_data.get("status"),
        duration_ms=event_data.get("duration_ms"),
        level=log_level,
        metadata=event_data.get("metadata") or {},
    )
