"""Framework-neutral backup, import, and holder-library use cases."""

from __future__ import annotations

import os
import tempfile
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from core.application.admin_operations import record_admin_operation
from core.application.authorization import Capability, require_capability
from core.application.context import RequestContext
from core.audit import AuditActor, AuditService
from core.backup_bundle import (
    BackupBundleError,
    BackupImportResult,
    build_backup_bundle,
    import_backup_bundle,
)
from core.db_import import DbImportPreview, MergeResult, merge_database_from_file, validate_sqlite_db
from core.telemetry import TelemetryService
from modules.coi.holders import (
    HolderMergeResult,
    append_coi_holder,
    export_coi_holders_bytes,
    holder_library_path_display,
    load_coi_holders,
    merge_coi_holders_from_bytes,
)

# Streamlit Cloud free tier is memory-constrained; refuse oversized prepared zips.
DEFAULT_PREPARED_BACKUP_MAX_BYTES = 200 * 1024 * 1024
PREPARED_BACKUP_DIR = Path(".cache") / "backups"


@dataclass(frozen=True)
class PreparedBackup:
    """Metadata for a file-backed prepared backup (never holds zip bytes)."""

    path: Path
    filename: str
    size_bytes: int
    created_at: str


class BackupService:
    """Application service for local backup and restore operations."""

    def __init__(
        self,
        session: Session,
        *,
        actor: AuditActor | None = None,
        context: RequestContext | None = None,
        target_engine=None,
        db_path: str | Path = "insurance_data.db",
        prepared_backup_dir: str | Path | None = None,
    ) -> None:
        self.session = session
        self.context = context
        self.actor = actor or (context.actor if context is not None else None)
        self.target_engine = target_engine or session.get_bind()
        self.db_path = Path(db_path)
        self.prepared_backup_dir = Path(prepared_backup_dir) if prepared_backup_dir else PREPARED_BACKUP_DIR
        self.audit = AuditService(session)
        self.telemetry = TelemetryService(session)

    def _require(self, capability: Capability) -> None:
        require_capability(self.context, capability)

    def build_unified_backup(self) -> bytes:
        self._require(Capability.ADMIN_BACKUP)
        return build_backup_bundle(self.session, self.db_path)

    def prepare_unified_backup_file(
        self,
        *,
        max_bytes: int | None = DEFAULT_PREPARED_BACKUP_MAX_BYTES,
    ) -> PreparedBackup:
        """Write a sanitized backup zip under the prepared-backup cache directory.

        Session/UI layers must store only the returned metadata, never the zip bytes.
        """
        self._require(Capability.ADMIN_BACKUP)
        payload = self.build_unified_backup()
        size_bytes = len(payload)
        if max_bytes is not None and size_bytes > int(max_bytes):
            raise BackupBundleError(
                f"Prepared backup is {size_bytes} bytes, which exceeds the "
                f"{int(max_bytes)} byte limit for Streamlit Cloud downloads."
            )

        self.prepared_backup_dir.mkdir(parents=True, exist_ok=True)
        created_at = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        filename = f"insurance_app_backup_{created_at}.zip"
        path = self.prepared_backup_dir / f"{created_at}_{uuid.uuid4().hex[:12]}.zip"
        path.write_bytes(payload)
        return PreparedBackup(
            path=path,
            filename=filename,
            size_bytes=size_bytes,
            created_at=created_at,
        )

    def read_prepared_backup_bytes(self, path: str | Path) -> bytes:
        self._require(Capability.ADMIN_BACKUP)
        backup_path = Path(path)
        if not backup_path.is_file():
            raise BackupBundleError(f"Prepared backup file not found: {backup_path}")
        return backup_path.read_bytes()

    def cleanup_prepared_backup(self, path: str | Path | None) -> None:
        self._require(Capability.ADMIN_BACKUP)
        if not path:
            return
        backup_path = Path(path)
        try:
            backup_path.unlink(missing_ok=True)
        except OSError:
            pass

    def import_unified_backup(self, data: bytes) -> BackupImportResult:
        self._require(Capability.ADMIN_RESTORE)
        try:
            result = import_backup_bundle(self.target_engine, self.session, data)
        except Exception as exc:
            self._record_operation(
                audit_action="admin.backup_imported",
                audit_outcome="failure",
                audit_metadata={"reason": str(exc)},
                event_name="admin_app_backup_merge",
                event_status="failure",
                event_message=str(exc),
                log_name="admin_app_backup_merge",
                log_level="error",
                log_status="failure",
                log_message=str(exc),
            )
            raise

        self._record_operation(
            audit_action="admin.backup_imported",
            audit_outcome="success",
            audit_metadata={
                "source": "unified_backup",
                "imported_policies": result.database.imported_policies,
                "imported_customers": result.database.imported_customers,
                "imported_holders": result.holders.imported,
                "imported_audit_events": result.telemetry.imported_audit_events,
            },
            event_name="admin_app_backup_merge",
            event_count=result.database.imported_policies,
            event_metadata={
                "imported_customers": result.database.imported_customers,
                "imported_holders": result.holders.imported,
                "imported_app_events": result.telemetry.imported_app_events,
                "imported_api_usage": result.telemetry.imported_api_usage,
                "skipped_policy_duplicates": result.database.skipped_duplicates,
                "skipped_holder_duplicates": result.holders.skipped_duplicates,
                "skipped_app_event_duplicates": result.telemetry.skipped_app_events,
                "skipped_api_usage_duplicates": result.telemetry.skipped_api_usage,
            },
            log_name="admin_app_backup_merge",
            log_metadata={
                "imported_policies": result.database.imported_policies,
                "imported_holders": result.holders.imported,
                "imported_app_events": result.telemetry.imported_app_events,
                "imported_api_usage": result.telemetry.imported_api_usage,
            },
        )
        return result

    def preview_database_import(self, data: bytes) -> DbImportPreview:
        self._require(Capability.ADMIN_RESTORE)
        return self._with_uploaded_db(data, validate_sqlite_db)

    def merge_database_import(self, data: bytes) -> MergeResult:
        self._require(Capability.ADMIN_RESTORE)
        try:
            result = self._with_uploaded_db(
                data,
                lambda path: merge_database_from_file(self.target_engine, path),
            )
        except Exception as exc:
            self._record_operation(
                audit_action="admin.database_imported",
                audit_outcome="failure",
                audit_metadata={"reason": str(exc)},
                event_name="admin_database_merge",
                event_status="failure",
                event_message=str(exc),
                event_metadata={"action": "merge"},
                log_name="admin_database_merge",
                log_level="error",
                log_status="failure",
                log_message=str(exc),
            )
            raise

        self._record_operation(
            audit_action="admin.database_imported",
            audit_outcome="success",
            audit_metadata={
                "source": "database_backup",
                "imported_policies": result.imported_policies,
                "imported_customers": result.imported_customers,
            },
            event_name="admin_database_merge",
            event_count=result.imported_policies,
            event_metadata={
                "skipped_duplicates": result.skipped_duplicates,
                "imported_customers": result.imported_customers,
                "imported_relationships": result.imported_relationships,
                "error_count": len(result.errors or []),
            },
            log_name="admin_database_merge",
            log_metadata={
                "imported_policies": result.imported_policies,
                "skipped_duplicates": result.skipped_duplicates,
                "imported_customers": result.imported_customers,
                "imported_relationships": result.imported_relationships,
            },
        )
        return result

    def export_holder_library(self) -> bytes:
        self._require(Capability.ADMIN_BACKUP)
        return export_coi_holders_bytes(session=self.session)

    def merge_holder_library(self, data: bytes) -> HolderMergeResult:
        self._require(Capability.ADMIN_RESTORE)
        try:
            result = merge_coi_holders_from_bytes(data, session=self.session)
        except Exception as exc:
            self._record_operation(
                audit_action="admin.holder_imported",
                audit_outcome="failure",
                audit_metadata={"reason": str(exc)},
                event_name="admin_holder_library_merge",
                event_status="failure",
                event_message=str(exc),
                log_name="admin_holder_library_merge",
                log_level="error",
                log_status="failure",
                log_message=str(exc),
            )
            raise

        self._record_operation(
            audit_action="admin.holder_imported",
            audit_outcome="success",
            audit_metadata={"source": "holder_library", "imported_holders": result.imported},
            event_name="admin_holder_library_merge",
            event_count=result.imported,
            event_metadata={
                "skipped_duplicates": result.skipped_duplicates,
                "error_count": len(result.errors or []),
            },
            log_name="admin_holder_library_merge",
            log_metadata={
                "imported": result.imported,
                "skipped_duplicates": result.skipped_duplicates,
            },
        )
        return result

    def load_holder_library(self) -> dict[str, dict[str, str]]:
        return load_coi_holders(session=self.session)

    def append_holder(
        self,
        *,
        name: str,
        address: str = "",
        city: str = "",
        state: str = "",
        zip_code: str = "",
        email: str = "",
    ) -> dict[str, str]:
        return append_coi_holder(
            name=name,
            address=address,
            city=city,
            state=state,
            zip_code=zip_code,
            email=email,
        )

    def holder_library_path_display(self) -> str:
        return holder_library_path_display()

    def record_backup_export(
        self,
        action: str,
        outcome: str = "success",
        metadata: dict[str, Any] | None = None,
    ) -> None:
        self._require(Capability.ADMIN_BACKUP)
        self._record_operation(
            audit_action=action,
            audit_outcome=outcome,
            audit_metadata=metadata,
        )

    def record_holder_reload(self) -> None:
        self._record_operation(
            event_name="admin_holder_library_reload",
            log_name="admin_holder_library_reload",
        )

    def _record_operation(self, **kwargs: Any) -> None:
        record_admin_operation(
            self.session,
            audit=self.audit,
            telemetry=self.telemetry,
            actor=self.actor,
            **kwargs,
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
