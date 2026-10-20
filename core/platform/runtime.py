"""Service factory and session lifecycle helpers for backend callers."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from typing import cast

from sqlalchemy.engine import Engine

from core.application.admin_service import AdminService
from core.application.agent.settings import AgentSettings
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
from core.application.inbox_triage import (
    InboxTriageReviewService,
    InboxTriageService,
    InboxTriageSettings,
    MailboxConnectionService,
    MailboxCredentialStore,
)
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
from core.platform.production import validate_production_environment
from core.platform.unit_of_work import UnitOfWork
from core.telemetry import TelemetryService
from integrations.bitrix import BitrixClient, BitrixPremiumImportService
from integrations.bitrix.cancellation_import import BitrixCancellationImportService
from integrations.bitrix.contact_import import BitrixContactImportService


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
        self.agent_settings = AgentSettings.from_env()
        self.inbox_triage_settings = InboxTriageSettings.from_env()
        # Tests replace these to run the pipeline without Gmail, Jev or Gemini.
        self.inbox_triage_providers = None
        self.agent_runtime_factory = None
        # Set by the web app: Gmail OAuth is web configuration (see web/app.py).
        self.gmail_oauth_config = None
        self._agent_registry = None
        self._agent_actions = None
        self._agent_model = None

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

    def bitrix_client(self, session_override: str | None = None) -> BitrixClient:
        url = resolve_bitrix_webhook_url(self.settings, session_override)
        return BitrixClient(url)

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

    # In-app assistant ---------------------------------------------------------

    def current_agent_settings(self) -> AgentSettings:
        """Re-read the flag so ``AGENT_ENABLED=false`` stops work without a deploy."""

        try:
            current = AgentSettings.from_env()
        except ValueError:
            return AgentSettings()
        if not current.enabled:
            return current
        return self.agent_settings

    def agent_api_key(self, settings: AgentSettings) -> str:
        """The API key for the assistant's configured provider."""

        if settings.provider == "openai":
            return self.settings.openai_api_key
        return self.settings.gemini_api_key

    def agent_registry(self):
        if self._agent_registry is None:
            from core.application.agent.registry import build_default_registry

            self._agent_registry = build_default_registry()
        return self._agent_registry

    def agent_actions(self):
        if self._agent_actions is None:
            from core.application.agent.features import build_default_actions

            self._agent_actions = build_default_actions()
        return self._agent_actions

    def crm_client(self) -> BitrixClient:
        """Bitrix client for interactive assistant calls: short timeout, one retry.

        Chat must answer within the reply deadline, so it does not reuse the sync
        client's long retry schedule.
        """

        url = resolve_bitrix_webhook_url(self.settings)
        if not url:
            from core.application.errors import ResourceNotFoundError

            raise ResourceNotFoundError("Bitrix is not connected.", error_code="crm.not_configured")
        return BitrixClient(url, timeout=10, retry_delays=(1.0,))

    def agent_runtime(self, settings: AgentSettings):
        """A runtime over one shared model client, rebuilt only if provider, model or key change."""

        from integrations.agent.pydantic_runtime import PydanticAIRuntime, build_model

        key = (settings.provider, settings.model, self.agent_api_key(settings))
        if self._agent_model is None or self._agent_model[0] != key:
            self._agent_model = (key, *build_model(*key))
        _, model, model_settings = self._agent_model
        return PydanticAIRuntime(model, model_settings)

    def agent_service(self, context: RequestContext, *, web_session_id: int | None):
        from core.application.agent.executor import ToolExecutor
        from core.application.agent.service import AgentService
        from core.application.agent.skills import skill_catalog_text
        from integrations.agent.pydantic_runtime import CODEC

        factory = self.agent_runtime_factory or self.agent_runtime
        registry = self.agent_registry()
        return AgentService(
            unit_of_work=self.unit_of_work,
            settings=self.agent_settings,
            registry=registry,
            executor=ToolExecutor(registry, self.unit_of_work, runtime=self),
            runtime_factory=factory,
            codec=CODEC,
            context=context,
            web_session_id=web_session_id,
            actions=self.agent_actions(),
            app_runtime=self,
            settings_source=self.current_agent_settings,
            skills=skill_catalog_text,
        )

    def inbox_mailbox_store(self, session) -> MailboxCredentialStore | None:
        """The shared-mailbox grant store, or None until Google OAuth is configured."""

        settings = self.settings
        if not (
            settings.gmail_token_encryption_key
            and settings.google_oauth_client_id
            and settings.google_oauth_client_secret
        ):
            return None
        return MailboxCredentialStore(
            session,
            encryption_key=settings.gmail_token_encryption_key,
            client_id=settings.google_oauth_client_id,
            client_secret=settings.google_oauth_client_secret,
        )

    def inbox_oauth_config(self):
        """OAuth client for connecting the shared mailbox, or None until it is configured."""

        from core.gmail_service import GmailOAuthConfig

        settings = self.settings
        redirect_uri = self.inbox_triage_settings.oauth_redirect_uri
        if not (
            settings.gmail_token_encryption_key
            and settings.google_oauth_client_id
            and settings.google_oauth_client_secret
            and redirect_uri
        ):
            return None
        return GmailOAuthConfig(
            client_id=settings.google_oauth_client_id,
            client_secret=settings.google_oauth_client_secret,
            redirect_uri=redirect_uri,
        )

    def inbox_mailbox_connection(self, session) -> MailboxConnectionService:
        return MailboxConnectionService(
            session, encryption_key=self.settings.gmail_token_encryption_key
        )

    def inbox_triage_review(self, session, context: RequestContext) -> InboxTriageReviewService:
        return InboxTriageReviewService(
            session, context, mailbox=self.inbox_triage_settings.mailbox
        )

    def inbox_triage(self) -> InboxTriageService:
        """Shadow-mode pipeline: Gmail (read-only) → Jev gate → Gemini details → policy match."""

        settings = self.inbox_triage_settings
        store_ready = bool(
            self.settings.gmail_token_encryption_key
            and self.settings.google_oauth_client_id
            and self.settings.google_oauth_client_secret
        )
        if self.inbox_triage_providers is not None:
            reader_factory, gate, extractor = self.inbox_triage_providers
        else:
            reader_factory, gate, extractor = self._inbox_triage_providers(settings)
        return InboxTriageService(
            unit_of_work=self.unit_of_work,
            settings=settings,
            credential_store=self.inbox_mailbox_store if store_ready else None,
            reader_factory=reader_factory,
            gate=gate,
            extractor=extractor,
        )

    def _inbox_triage_providers(self, settings: InboxTriageSettings):
        from core.gmail_service import build_gmail_service
        from integrations.inbox_triage import GeminiDetailExtractor, GmailMailboxReader, JevGate

        def reader_factory(credentials):
            return GmailMailboxReader(build_gmail_service(credentials))

        if not settings.enabled:
            return reader_factory, None, None
        gate = (
            JevGate(
                api_key=settings.jev_api_key,
                base_url=settings.jev_base_url,
                model=settings.jev_model,
                timeout_seconds=settings.request_seconds,
            )
            if settings.jev_api_key
            else None
        )
        extractor = (
            GeminiDetailExtractor(
                api_key=self.settings.gemini_api_key,
                model=settings.extract_model,
                timeout_seconds=settings.request_seconds,
            )
            if self.settings.gemini_api_key
            else None
        )
        return reader_factory, gate, extractor
