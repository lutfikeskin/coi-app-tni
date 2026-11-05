"""Framework-neutral admin use cases."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from core.app_auth import (
    STATUS_DENIED,
    STATUS_PENDING,
    approve_user,
    deny_user,
    list_recent_app_users,
    list_users_by_status,
)
from core.application.authorization import Capability, require_capability
from core.application.context import RequestContext
from core.application.usage_service import UsageService
from core.audit import AuditActor, AuditService
from core.database import AppUser
from core.platform.config import RuntimeSettings
from core.telemetry import TelemetryService, log_event


@dataclass(frozen=True)
class AdminActionResult:
    success: bool
    message: str
    count: int | None = None
    data: Any | None = None


@dataclass(frozen=True)
class UserApprovalData:
    pending: list[AppUser]
    recent: list[AppUser]
    admin_user: AppUser | None
    admin_actor: AuditActor


class AdminService:
    def __init__(
        self,
        session: Session,
        *,
        actor: AuditActor | None = None,
        context: RequestContext | None = None,
        settings: RuntimeSettings | None = None,
    ) -> None:
        self.session = session
        self.context = context
        self.actor = actor or (context.actor if context is not None else None)
        self.settings = settings or RuntimeSettings.from_env()
        self.audit = AuditService(session)
        self.telemetry = TelemetryService(session)

    def _require(self, capability: Capability) -> None:
        require_capability(self.context, capability)

    def reset_daily_usage_meter(self) -> AdminActionResult:
        self._require(Capability.ADMIN_USAGE)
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

    def user_approval_overview(self, admin_email: str) -> UserApprovalData:
        self._require(Capability.ADMIN_USERS)
        normalized = (admin_email or "").strip().lower()
        admin_user = self.session.query(AppUser).filter(AppUser.email == normalized).one_or_none()
        admin_actor = AuditActor(
            admin_user.id if admin_user else None,
            normalized,
            "admin",
        )
        recent = [
            user
            for user in list_recent_app_users(self.session)
            if user.status != STATUS_DENIED or user.email == normalized
        ]
        return UserApprovalData(
            pending=list_users_by_status(self.session, STATUS_PENDING),
            recent=recent,
            admin_user=admin_user,
            admin_actor=admin_actor,
        )

    def _can_administer_users(self, admin_email: str) -> bool:
        normalized = (admin_email or "").strip().lower()
        if normalized in self.settings.admin_emails:
            return True
        if self.actor and self.actor.role == "admin":
            return (self.actor.email or "").strip().lower() == normalized
        admin_user = self.session.query(AppUser).filter(AppUser.email == normalized).one_or_none()
        return (
            admin_user is not None
            and admin_user.role == "admin"
            and admin_user.status == "approved"
        )

    def approve_app_user(self, user_id: int, admin_email: str) -> AdminActionResult:
        self._require(Capability.ADMIN_USERS)
        if not self._can_administer_users(admin_email):
            return AdminActionResult(False, "Only configured admins can approve users.")
        user = self.session.query(AppUser).filter(AppUser.id == user_id).one()
        previous_status = user.status
        approved = approve_user(
            self.session,
            user_id=user_id,
            approved_by=admin_email,
        )
        self.audit.record(
            "admin.user_approved",
            category="users",
            outcome="success",
            actor=self.actor,
            object_type="app_user",
            object_id=approved.id,
            metadata={"previous_status": previous_status, "status": "approved"},
        )
        return AdminActionResult(
            True,
            f"Approved {approved.email}.",
            data=approved,
        )

    def deny_app_user(self, user_id: int, admin_email: str) -> AdminActionResult:
        self._require(Capability.ADMIN_USERS)
        if not self._can_administer_users(admin_email):
            return AdminActionResult(False, "Only configured admins can deny users.")
        user = self.session.query(AppUser).filter(AppUser.id == user_id).one()
        previous_status = user.status
        denied = deny_user(
            self.session,
            user_id=user_id,
            denied_by=admin_email,
        )
        self.audit.record(
            "admin.user_denied",
            category="users",
            outcome="success",
            actor=self.actor,
            object_type="app_user",
            object_id=denied.id,
            metadata={"previous_status": previous_status, "status": "denied"},
        )
        return AdminActionResult(
            True,
            f"Denied {denied.email}.",
            data=denied,
        )

    def record_api_key_updated(self) -> AdminActionResult:
        self._require(Capability.ADMIN_SECRETS)
        self.audit.record(
            "admin.api_key_updated",
            category="admin",
            outcome="success",
            actor=self.actor,
            object_type="setting",
            object_id="gemini_api_key",
        )
        return AdminActionResult(True, "Settings saved successfully!")

    def purge_telemetry(
        self,
        retention_days: int | None = None,
        *,
        audit_action: str = "admin.telemetry_cleanup",
        record_when_empty: bool = True,
        source: str | None = None,
    ) -> AdminActionResult:
        self._require(Capability.ADMIN_RETENTION)
        days = retention_days or self.settings.event_retention_days
        deleted = self.telemetry.purge_old_events(days)
        metadata = {"retention_days": days}
        if source:
            metadata["source"] = source
        if deleted or record_when_empty:
            self.audit.record(
                audit_action,
                category="admin",
                outcome="success",
                actor=self.actor,
                object_type="telemetry",
                object_id="retention",
                metadata={**metadata, "deleted": deleted} if source else metadata,
            )
            self.telemetry.record_event(
                "admin_telemetry_retention_cleanup",
                category="admin",
                status="success",
                count_value=deleted,
                metadata=metadata,
            )
            log_event(
                "admin_telemetry_retention_cleanup",
                status="success",
                metadata={**metadata, "deleted": deleted},
            )
        return AdminActionResult(True, f"Deleted {deleted} old telemetry events.", deleted)

    def retention_preview(self) -> tuple[int, int]:
        """(telemetry events, audit events) the retention cleanups would delete now."""
        self._require(Capability.ADMIN_RETENTION)
        return (
            self.telemetry.count_old_events(self.settings.event_retention_days),
            self.audit.count_expired(self.settings.audit_retention_days),
        )

    def purge_audit(
        self,
        retention_days: int | None = None,
        *,
        record_when_empty: bool = True,
    ) -> AdminActionResult:
        self._require(Capability.ADMIN_RETENTION)
        days = retention_days or self.settings.audit_retention_days
        deleted = self.audit.purge_expired(days)
        if deleted or record_when_empty:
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
