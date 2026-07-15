"""Service factory and session lifecycle helpers for backend callers."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from typing import cast

from sqlalchemy.engine import Engine

from core.application.admin_service import AdminService
from core.application.artifact_storage import ArtifactStore, InMemoryArtifactStore
from core.application.artifact_storage_fs import FileSystemArtifactStore
from core.application.auth_workflow import AuthWorkflowService
from core.application.backup_service import BackupService
from core.application.coi_delivery import COIDeliveryService
from core.application.coi_workflow import COIWorkflowService
from core.application.context import RequestContext
from core.application.extraction_runs import ExtractionRunService
from core.application.extraction_quality import ExtractionQualityService
from core.application.identity_service import IdentityService
from core.application.policy_services import PolicyPersistenceService, PolicyQueryService
from core.application.policy_review import PolicyReviewService
from core.application.database_reports import DatabaseReportService
from core.application.portfolio import PortfolioService
from core.application.job_operations import JobOperationsService
from core.application.report_jobs import InlineOutboxDrainer, ReportJobExecutor, ReportJobService
from core.application.telemetry_queries import TelemetryQueryService
from core.audit import AuditActor, AuditService
from core.coi_draft_operations import COIDraftOperationService
from core.database import get_db_engine, get_session
from core.extraction_service import ExtractionService
from core.gmail_credentials import GmailCredentialService
from core.platform.bitrix_config import resolve_bitrix_webhook_url
from core.platform.config import RuntimeSettings
from core.platform.unit_of_work import UnitOfWork
from core.application.bitrix_sync import BitrixSyncService
from core.application.usage_service import UsageService
from core.application.web_auth_attempts import WebAuthAttemptService
from core.application.web_sessions import WebSessionService
from core.telemetry import TelemetryService
from integrations.bitrix import BitrixClient, BitrixPremiumImportService


class AppRuntime:
    """Backend service factory shared by Streamlit and future frontends."""

    def __init__(
        self,
        engine: Engine | None = None,
        settings: RuntimeSettings | None = None,
        *,
        artifact_store: ArtifactStore | None = None,
    ) -> None:
        self.engine: Engine = cast(
            Engine,
            engine if engine is not None else get_db_engine(),
        )
        self.settings = settings if settings is not None else RuntimeSettings.from_env()
        if artifact_store is not None:
            self._artifact_store = artifact_store
        else:
            artifact_dir = (getattr(self.settings, "artifact_dir", None) or "").strip()
            if not artifact_dir:
                artifact_dir = (os.environ.get("WEB_ARTIFACT_DIR") or "").strip()
            self._artifact_store = (
                FileSystemArtifactStore(artifact_dir)
                if artifact_dir
                else InMemoryArtifactStore()
            )

    def web_auth_attempts(self, session) -> WebAuthAttemptService:
        return WebAuthAttemptService(session)

    def web_sessions(
        self,
        session,
        *,
        absolute_hours: int = 8,
        idle_minutes: int = 60,
    ) -> WebSessionService:
        return WebSessionService(
            session,
            absolute_hours=absolute_hours,
            idle_minutes=idle_minutes,
        )

    def unit_of_work(self) -> UnitOfWork:
        """Create an explicit transaction boundary for HTTP and worker use cases."""

        return UnitOfWork(self.engine)

    @contextmanager
    def session_scope(self) -> Iterator:
        """Open the legacy Streamlit transaction boundary.

        This compatibility helper commits on normal exit. New HTTP and worker
        callers should use ``unit_of_work()`` and commit explicitly. Services
        opened inside this legacy scope may still commit independently until
        their service family is migrated.
        """
        session = get_session(self.engine)
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def policy_queries(self, session) -> PolicyQueryService:
        return PolicyQueryService(session)

    def policy_persistence(
        self,
        session,
        actor: AuditActor | None = None,
    ) -> PolicyPersistenceService:
        return PolicyPersistenceService(session, actor=actor)

    def policy_review(
        self,
        session,
        actor: AuditActor | None = None,
    ) -> PolicyReviewService:
        return PolicyReviewService(session, actor=actor)

    def extraction_runs(
        self,
        session,
        actor: AuditActor | None = None,
    ) -> ExtractionRunService:
        return ExtractionRunService(session, actor=actor)

    def extraction_quality(self, session) -> ExtractionQualityService:
        return ExtractionQualityService(session)

    def extraction(self, session) -> ExtractionService:
        return ExtractionService(session)

    def portfolio(
        self,
        session,
        actor: AuditActor | None = None,
    ) -> PortfolioService:
        return PortfolioService(session, actor=actor)

    def identity(self, session) -> IdentityService:
        return IdentityService(session)

    def database_reports(
        self,
        session,
        actor: AuditActor | None = None,
    ) -> DatabaseReportService:
        return DatabaseReportService(session, actor=actor)

    def job_operations(
        self,
        session,
        actor: AuditActor | None = None,
    ) -> JobOperationsService:
        return JobOperationsService(session, actor=actor)

    def report_jobs(
        self,
        session,
        actor: AuditActor | None = None,
    ) -> ReportJobService:
        return ReportJobService(session, actor=actor)

    def artifact_store(self) -> ArtifactStore:
        return self._artifact_store

    def report_job_executor(self) -> ReportJobExecutor:
        return ReportJobExecutor(self.engine, self._artifact_store)

    def inline_outbox_drainer(self) -> InlineOutboxDrainer:
        return InlineOutboxDrainer(self.engine, self.report_job_executor())

    def coi_workflow(
        self,
        session,
        actor: AuditActor | None = None,
    ) -> COIWorkflowService:
        return COIWorkflowService(session=session, actor=actor)

    def gmail_credentials(
        self,
        session,
        *,
        oauth_config=None,
        encryption_key: str | None = None,
    ) -> GmailCredentialService:
        return GmailCredentialService(
            session,
            oauth_config=oauth_config,
            encryption_key=encryption_key or self.settings.gmail_token_encryption_key,
        )

    def coi_draft_operations(self, session) -> COIDraftOperationService:
        return COIDraftOperationService(session)

    def auth_workflow(self, session) -> AuthWorkflowService:
        return AuthWorkflowService(session)

    def coi_delivery(
        self,
        session,
        actor: AuditActor | None = None,
    ) -> COIDeliveryService:
        return COIDeliveryService(session, actor=actor)

    def admin(
        self,
        session,
        actor: AuditActor | None = None,
        *,
        context: RequestContext | None = None,
    ) -> AdminService:
        return AdminService(
            session,
            actor=actor,
            context=context,
            settings=self.settings,
        )

    def backup(
        self,
        session,
        actor: AuditActor | None = None,
        *,
        context: RequestContext | None = None,
    ) -> BackupService:
        return BackupService(
            session,
            actor=actor,
            context=context,
            target_engine=self.engine,
        )

    def audit(self, session) -> AuditService:
        return AuditService(session)

    def telemetry(self, session) -> TelemetryService:
        return TelemetryService(session)

    def telemetry_queries(self, session) -> TelemetryQueryService:
        return TelemetryQueryService(session)

    def usage(self, session) -> UsageService:
        return UsageService(session)

    def bitrix_client(self, session_override: str | None = None) -> BitrixClient:
        url = resolve_bitrix_webhook_url(self.settings, session_override)
        return BitrixClient(url)

    def bitrix_premium_import(
        self,
        session,
        actor: AuditActor | None = None,
    ) -> BitrixPremiumImportService:
        return BitrixPremiumImportService(session, actor=actor)

    def bitrix_sync(
        self,
        session,
        actor: AuditActor | None = None,
        *,
        interval_hours: int | None = None,
    ) -> BitrixSyncService:
        hours = interval_hours if interval_hours is not None else self.settings.bitrix_sync_interval_hours
        return BitrixSyncService(session, actor=actor, interval_hours=hours)
