"""Service factory and session lifecycle helpers for backend callers."""

from __future__ import annotations

import os
import threading
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import contextmanager
from typing import cast

from sqlalchemy.engine import Engine

from core.application.admin_service import AdminService
from core.application.artifact_storage import ArtifactStore
from core.application.auth_workflow import AuthWorkflowService
from core.application.bitrix_sync import BitrixSyncService
from core.application.coi_composition import CoiCompositionService
from core.application.coi_delivery import COIDeliveryService
from core.application.coi_gmail_drafts import CoiGmailDraftService
from core.application.coi_query import CoiQueryService
from core.application.coi_workflow import COIWorkflowService
from core.application.context import RequestContext
from core.application.database_reports import DatabaseReportService
from core.application.extraction_jobs import (
    ExtractionJobExecutor,
    ExtractionJobService,
    RoutedJobExecutor,
)
from core.application.extraction_quality import ExtractionQualityService
from core.application.extraction_runs import ExtractionRunService
from core.application.identity_service import IdentityService
from core.application.job_dispatch import CeleryJobDispatcher, InlineJobDispatcher, JobDispatcher
from core.application.job_maintenance import JobMaintenanceService
from core.application.job_operations import JobOperationsService
from core.application.malware_scan import MalwareScanner, build_malware_scanner
from core.application.notifications import NotificationService
from core.application.policy_cancellations import PolicyCancellationService
from core.application.policy_review import PolicyReviewService
from core.application.policy_revisions import PolicyRevisionService
from core.application.policy_services import PolicyPersistenceService, PolicyQueryService
from core.application.portfolio import PortfolioService
from core.application.report_jobs import InlineOutboxDrainer, ReportJobExecutor, ReportJobService
from core.application.telemetry_queries import TelemetryQueryService
from core.application.usage_service import UsageService
from core.application.web_auth_attempts import WebAuthAttemptService
from core.application.web_sessions import WebSessionService
from core.audit import AuditActor, AuditService
from core.coi_draft_operations import COIDraftOperationService
from core.database import get_db_engine, get_session
from core.extraction_service import ExtractionService
from core.gmail_credentials import GmailCredentialService
from core.platform.artifact_storage import ArtifactStorageSettings, build_artifact_store
from core.platform.bitrix_config import resolve_bitrix_webhook_url
from core.platform.config import RuntimeSettings
from core.platform.plugins import agent_plugin
from core.platform.production import validate_production_environment
from core.platform.unit_of_work import UnitOfWork
from core.telemetry import TelemetryService
from integrations.bitrix import BitrixClient, BitrixPremiumImportService
from integrations.bitrix.cancellation_import import BitrixCancellationImportService
from integrations.bitrix.client import (
    RETRY_DELAYS_SECONDS,
    BitrixRateLimiter,
    BitrixUserProfileCache,
)
from integrations.bitrix.contact_import import BitrixContactImportService

_MAX_BITRIX_SHARED_WEBHOOKS = 64


def build_default_artifact_store() -> ArtifactStore:
    """Select memory, filesystem, or S3 artifact storage from environment."""

    return build_artifact_store(ArtifactStorageSettings.from_env())


class AppRuntime:
    """Backend service factory for FastAPI, workers, and scripts."""

    def __init__(
        self,
        engine: Engine | None = None,
        settings: RuntimeSettings | None = None,
        *,
        artifact_store: ArtifactStore | None = None,
        job_dispatcher: JobDispatcher | None = None,
        malware_scanner: MalwareScanner | None = None,
    ) -> None:
        validate_production_environment()
        self.engine: Engine = cast(
            Engine,
            engine if engine is not None else get_db_engine(),
        )
        self.settings = settings if settings is not None else RuntimeSettings.from_env()
        self._artifact_store = artifact_store or build_default_artifact_store()
        self._job_dispatcher = job_dispatcher
        self._malware_scanner = malware_scanner or build_malware_scanner(
            environment=os.environ.get("APP_ENV") or "development"
        )
        # Set by the web app: Gmail OAuth is web configuration (see web/app.py).
        self.gmail_oauth_config = None
        # Shared per-webhook Bitrix rate limiters and bounded TTL profile caches (H4).
        self._bitrix_shared: OrderedDict[str, tuple[BitrixRateLimiter, BitrixUserProfileCache]] = (
            OrderedDict()
        )
        self._bitrix_shared_lock = threading.Lock()
        # The in-app assistant's settings and services; None when it is not installed
        # (core/platform/plugins.py).
        plugin = agent_plugin()
        self.agent = plugin.attach(self) if plugin is not None else None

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
        """Open a commit-on-exit session for scripts and compatibility callers.

        This helper commits on normal exit. New HTTP and worker
        callers should use ``unit_of_work()`` and commit explicitly. Services
        opened inside this scope may still commit independently until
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

    def policy_revisions(
        self,
        session,
        actor: AuditActor | None = None,
    ) -> PolicyRevisionService:
        return PolicyRevisionService(session, actor=actor)

    def policy_review(
        self,
        session,
        actor: AuditActor | None = None,
    ) -> PolicyReviewService:
        return PolicyReviewService(session, actor=actor, artifact_store=self._artifact_store)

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

    def identity(
        self,
        session,
        actor: AuditActor | None = None,
    ) -> IdentityService:
        return IdentityService(session, actor=actor)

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

    def extraction_jobs(
        self,
        session,
        actor: AuditActor | None = None,
    ) -> ExtractionJobService:
        return ExtractionJobService(
            session,
            self._artifact_store,
            actor=actor,
            max_outstanding_jobs_per_user=self.settings.extraction_max_outstanding_jobs_per_user,
        )

    def artifact_store(self) -> ArtifactStore:
        return self._artifact_store

    def malware_scanner(self) -> MalwareScanner:
        return self._malware_scanner

    def report_job_executor(self) -> ReportJobExecutor:
        return ReportJobExecutor(self.engine, self._artifact_store)

    def extraction_job_executor(self) -> ExtractionJobExecutor:
        return ExtractionJobExecutor(
            self.engine,
            self._artifact_store,
            malware_scanner=self._malware_scanner,
            api_key=self.settings.gemini_api_key,
        )

    def routed_job_executor(self) -> RoutedJobExecutor:
        return RoutedJobExecutor(
            self.report_job_executor(),
            self.extraction_job_executor(),
            self.engine,
        )

    def inline_outbox_drainer(self) -> InlineOutboxDrainer:
        return InlineOutboxDrainer(self.engine, self.routed_job_executor())

    def job_dispatcher(self) -> JobDispatcher:
        if self._job_dispatcher is not None:
            return self._job_dispatcher
        mode = (os.environ.get("WEB_REPORT_JOBS_DISPATCH") or "").strip().lower()
        if mode == "celery":
            return CeleryJobDispatcher(self.engine)
        return InlineJobDispatcher(self.inline_outbox_drainer())

    def dispatch_job(self, job_uuid: str) -> bool:
        return bool(self.job_dispatcher().dispatch(job_uuid))

    def job_maintenance(
        self,
        *,
        republish_after_seconds: int | None = None,
    ) -> JobMaintenanceService:
        seconds = republish_after_seconds
        if seconds is None:
            raw = (os.environ.get("WEB_JOB_REPUBLISH_AFTER_SECONDS") or "300").strip()
            try:
                seconds = int(raw)
            except ValueError:
                seconds = 300
        return JobMaintenanceService(
            self.engine,
            self._artifact_store,
            job_dispatcher=self.job_dispatcher(),
            republish_after_seconds=seconds,
        )

    def coi_workflow(
        self,
        session,
        actor: AuditActor | None = None,
    ) -> COIWorkflowService:
        return COIWorkflowService(session=session, actor=actor)

    def coi_query(
        self,
        session,
        actor: AuditActor | None = None,
    ) -> CoiQueryService:
        return CoiQueryService(
            session,
            actor=actor,
            holders_path=self.settings.coi_holders_path,
        )

    def coi_composition(
        self,
        session,
        actor: AuditActor | None = None,
    ) -> CoiCompositionService:
        return CoiCompositionService(
            session,
            self._artifact_store,
            actor=actor,
            holders_path=self.settings.coi_holders_path,
        )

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

    def coi_gmail_drafts(
        self,
        session,
        *,
        actor: AuditActor | None = None,
        actor_user_id: int | None = None,
    ) -> CoiGmailDraftService:
        return CoiGmailDraftService(
            composition=self.coi_composition(session, actor=actor),
            draft_operations=self.coi_draft_operations(session),
            delivery=self.coi_delivery(session, actor=actor),
            actor_user_id=actor_user_id
            if actor_user_id is not None
            else (actor.user_id if actor else None),
        )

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

    def audit(self, session) -> AuditService:
        return AuditService(session)

    def telemetry(self, session) -> TelemetryService:
        return TelemetryService(session)

    def telemetry_queries(self, session) -> TelemetryQueryService:
        return TelemetryQueryService(session)

    def usage(self, session) -> UsageService:
        return UsageService(session)

    def _bitrix_shared_for(
        self, clean_url: str
    ) -> tuple[BitrixRateLimiter, BitrixUserProfileCache]:
        with self._bitrix_shared_lock:
            shared = self._bitrix_shared.get(clean_url)
            if shared is None:
                shared = (BitrixRateLimiter(), BitrixUserProfileCache())
                self._bitrix_shared[clean_url] = shared
                while len(self._bitrix_shared) > _MAX_BITRIX_SHARED_WEBHOOKS:
                    self._bitrix_shared.popitem(last=False)
            else:
                self._bitrix_shared.move_to_end(clean_url)
            return shared

    def bitrix_client(
        self,
        session_override: str | None = None,
        *,
        timeout: int = 30,
        retry_delays: tuple[float, ...] = RETRY_DELAYS_SECONDS,
    ) -> BitrixClient:
        url = resolve_bitrix_webhook_url(self.settings, session_override)
        clean_url = (url or "").strip().rstrip("/")
        if not clean_url:
            raise ValueError("Bitrix webhook URL is required.")
        if not clean_url.startswith("https://"):
            raise ValueError("Bitrix webhook URL must use https.")
        rate_limiter, profile_cache = self._bitrix_shared_for(clean_url)
        return BitrixClient(
            clean_url,
            timeout=timeout,
            retry_delays=retry_delays,
            rate_limiter=rate_limiter,
            profile_cache=profile_cache,
        )

    def bitrix_premium_import(
        self,
        session,
        actor: AuditActor | None = None,
    ) -> BitrixPremiumImportService:
        return BitrixPremiumImportService(session, actor=actor)

    def policy_cancellations(
        self,
        session,
        actor: AuditActor | None = None,
    ) -> PolicyCancellationService:
        return PolicyCancellationService(
            session,
            actor=actor,
            listeners=(NotificationService(session).on_cancellation_event,),
        )

    def notifications(self, session) -> NotificationService:
        return NotificationService(session)

    def bitrix_cancellation_import(
        self,
        session,
        actor: AuditActor | None = None,
    ) -> BitrixCancellationImportService:
        return BitrixCancellationImportService(
            session, self.policy_cancellations(session, actor=actor)
        )

    def bitrix_contact_import(
        self,
        session,
        actor: AuditActor | None = None,
    ) -> BitrixContactImportService:
        return BitrixContactImportService(session, actor=actor)

    def bitrix_sync(
        self,
        session,
        actor: AuditActor | None = None,
        *,
        interval_hours: int | None = None,
    ) -> BitrixSyncService:
        hours = (
            interval_hours
            if interval_hours is not None
            else self.settings.bitrix_sync_interval_hours
        )
        return BitrixSyncService(session, actor=actor, interval_hours=hours)
