"""Framework-neutral admin use cases."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from core.audit import AuditActor, AuditService
from core.platform.config import RuntimeSettings
from core.services import UsageService
from core.telemetry import TelemetryService, log_event


@dataclass(frozen=True)
class AdminActionResult:
    success: bool
    message: str
    count: int | None = None


class AdminService:
    def __init__(
        self,
        session: Session,
        *,
        actor: AuditActor | None = None,
        settings: RuntimeSettings | None = None,
    ) -> None:
        self.session = session
        self.actor = actor
        self.settings = settings or RuntimeSettings.from_env()
        self.audit = AuditService(session)
        self.telemetry = TelemetryService(session)

    def reset_daily_usage_meter(self) -> AdminActionResult:
        success, message = UsageService(self.session).clear_usage()
        self.audit.record(
            "admin.usage_reset",
            category="admin",
            outcome="success" if success else "failure",
            actor=self.actor,
            object_type="usage_meter",
            object_id="daily",
        )
        self.telemetry.record_event(
            "admin_usage_reset",
            category="admin",
            status="success" if success else "failure",
            metadata={"message": message},
        )
        log_event(
            "admin_usage_reset",
            status="success" if success else "failure",
            message=message,
        )
        return AdminActionResult(success=success, message=message)

    def purge_telemetry(self, retention_days: int | None = None) -> AdminActionResult:
        days = retention_days or self.settings.event_retention_days
        deleted = self.telemetry.purge_old_events(days)
        self.audit.record(
            "admin.telemetry_cleanup",
            category="admin",
            outcome="success",
            actor=self.actor,
            object_type="telemetry",
            object_id="retention",
            metadata={"retention_days": days},
        )
        self.telemetry.record_event(
            "admin_telemetry_retention_cleanup",
            category="admin",
            status="success",
            count_value=deleted,
            metadata={"retention_days": days},
        )
        log_event(
            "admin_telemetry_retention_cleanup",
            status="success",
            metadata={"deleted": deleted, "retention_days": days},
        )
        return AdminActionResult(True, f"Deleted {deleted} old telemetry events.", deleted)

    def purge_audit(self, retention_days: int | None = None) -> AdminActionResult:
        days = retention_days or self.settings.audit_retention_days
        deleted = self.audit.purge_expired(days)
        self.audit.record(
            "audit.retention_cleanup",
            category="admin",
            outcome="success",
            actor=self.actor,
            object_type="audit_log",
            object_id="retention",
            metadata={"retention_days": days},
        )
        return AdminActionResult(True, f"Deleted {deleted} expired audit events.", deleted)
