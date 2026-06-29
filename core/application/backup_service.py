"""Framework-neutral backup, import, and holder-library use cases."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from core.audit import AuditActor, AuditService
from core.backup_bundle import (
    BackupImportResult,
    build_backup_bundle,
    import_backup_bundle,
)
from core.db_import import DbImportPreview, MergeResult, merge_database_from_file, validate_sqlite_db
from core.telemetry import TelemetryService, log_event
from modules.coi.holders import (
    HolderMergeResult,
    export_coi_holders_bytes,
    holder_library_path_display,
    load_coi_holders,
    merge_coi_holders_from_bytes,
)


class BackupService:
    """Application service for local backup and restore operations."""

    def __init__(
        self,
        session: Session,
        *,
        actor: AuditActor | None = None,
        target_engine=None,
        db_path: str | Path = "insurance_data.db",
    ) -> None:
        self.session = session
        self.actor = actor
        self.target_engine = target_engine or session.get_bind()
        self.db_path = Path(db_path)
        self.audit = AuditService(session)
        self.telemetry = TelemetryService(session)

    def build_unified_backup(self) -> bytes:
        return build_backup_bundle(self.session, self.db_path)

    def import_unified_backup(self, data: bytes) -> BackupImportResult:
        try:
            result = import_backup_bundle(self.target_engine, self.session, data)
        except Exception as exc:
            self._record_audit("admin.backup_imported", "failure", {"reason": str(exc)})
            self.telemetry.record_event(
                "admin_app_backup_merge",
                category="admin",
                status="failure",
                message=str(exc),
            )
            log_event("admin_app_backup_merge", level="error", status="failure", message=str(exc))
            raise

        self._record_audit(
            "admin.backup_imported",
            "success",
            {
                "source": "unified_backup",
                "imported_policies": result.database.imported_policies,
                "imported_customers": result.database.imported_customers,
                "imported_holders": result.holders.imported,
                "imported_audit_events": result.telemetry.imported_audit_events,
            },
        )
        self.telemetry.record_event(
            "admin_app_backup_merge",
            category="admin",
            status="success",
            count_value=result.database.imported_policies,
            metadata={
                "imported_customers": result.database.imported_customers,
                "imported_holders": result.holders.imported,
                "imported_app_events": result.telemetry.imported_app_events,
                "imported_api_usage": result.telemetry.imported_api_usage,
                "skipped_policy_duplicates": result.database.skipped_duplicates,
                "skipped_holder_duplicates": result.holders.skipped_duplicates,
                "skipped_app_event_duplicates": result.telemetry.skipped_app_events,
                "skipped_api_usage_duplicates": result.telemetry.skipped_api_usage,
            },
        )
        log_event(
            "admin_app_backup_merge",
            status="success",
            metadata={
                "imported_policies": result.database.imported_policies,
                "imported_holders": result.holders.imported,
                "imported_app_events": result.telemetry.imported_app_events,
                "imported_api_usage": result.telemetry.imported_api_usage,
            },
        )
        return result

    def preview_database_import(self, data: bytes) -> DbImportPreview:
        return self._with_uploaded_db(data, validate_sqlite_db)

    def merge_database_import(self, data: bytes) -> MergeResult:
        try:
            result = self._with_uploaded_db(
                data,
                lambda path: merge_database_from_file(self.target_engine, path),
            )
        except Exception as exc:
            self._record_audit("admin.database_imported", "failure", {"reason": str(exc)})
            self.telemetry.record_event(
                "admin_database_merge",
                category="admin",
                status="failure",
                message=str(exc),
                metadata={"action": "merge"},
            )
            log_event("admin_database_merge", level="error", status="failure", message=str(exc))
            raise

        self.telemetry.record_event(
            "admin_database_merge",
            category="admin",
            status="success",
            count_value=result.imported_policies,
            metadata={
                "skipped_duplicates": result.skipped_duplicates,
                "imported_customers": result.imported_customers,
                "imported_relationships": result.imported_relationships,
                "error_count": len(result.errors or []),
            },
        )
        log_event(
            "admin_database_merge",
            status="success",
            metadata={
                "imported_policies": result.imported_policies,
                "skipped_duplicates": result.skipped_duplicates,
                "imported_customers": result.imported_customers,
                "imported_relationships": result.imported_relationships,
            },
        )
        self._record_audit(
            "admin.database_imported",
            "success",
            {
                "source": "database_backup",
                "imported_policies": result.imported_policies,
                "imported_customers": result.imported_customers,
            },
        )
        return result

    def export_holder_library(self) -> bytes:
        return export_coi_holders_bytes()

    def merge_holder_library(self, data: bytes) -> HolderMergeResult:
        try:
            result = merge_coi_holders_from_bytes(data)
        except Exception as exc:
            self._record_audit("admin.holder_imported", "failure", {"reason": str(exc)})
            self.telemetry.record_event(
                "admin_holder_library_merge",
                category="admin",
                status="failure",
                message=str(exc),
            )
            log_event("admin_holder_library_merge", level="error", status="failure", message=str(exc))
            raise

        self.telemetry.record_event(
            "admin_holder_library_merge",
            category="admin",
            status="success",
            count_value=result.imported,
            metadata={
                "skipped_duplicates": result.skipped_duplicates,
                "error_count": len(result.errors or []),
            },
        )
        log_event(
            "admin_holder_library_merge",
            status="success",
            metadata={
                "imported": result.imported,
                "skipped_duplicates": result.skipped_duplicates,
            },
        )
        self._record_audit(
            "admin.holder_imported",
            "success",
            {"source": "holder_library", "imported_holders": result.imported},
        )
        return result

    def load_holder_library(self) -> dict[str, dict[str, str]]:
        return load_coi_holders()

    def holder_library_path_display(self) -> str:
        return holder_library_path_display()

    def record_backup_export(
        self,
        action: str,
        outcome: str = "success",
        metadata: dict[str, Any] | None = None,
    ) -> None:
        self._record_audit(action, outcome, metadata)

    def record_holder_reload(self) -> None:
        self.telemetry.record_event(
            "admin_holder_library_reload",
            category="admin",
            status="success",
        )
        log_event("admin_holder_library_reload", status="success")

    def _record_audit(
        self,
        action: str,
        outcome: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        self.audit.record(
            action,
            category="admin",
            outcome=outcome,
            actor=self.actor,
            object_type="backup",
            object_id="application",
            metadata=metadata,
        )

    @staticmethod
    def _with_uploaded_db(data: bytes, callback):
        fd, temp_name = tempfile.mkstemp(suffix=".db")
        try:
            with os.fdopen(fd, "wb") as tmp:
                tmp.write(data)
            return callback(temp_name)
        finally:
            try:
                os.unlink(temp_name)
            except FileNotFoundError:
                pass
