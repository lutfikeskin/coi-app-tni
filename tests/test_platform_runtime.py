from __future__ import annotations

import pytest
from cryptography.fernet import Fernet

from core.application.admin_service import AdminService
from core.application.artifact_storage import InMemoryArtifactStore
from core.application.bitrix_sync import BitrixSyncService
from core.application.coi_delivery import COIDeliveryService
from core.application.coi_workflow import COIWorkflowService
from core.application.database_reports import DatabaseReportService
from core.application.extraction_jobs import ExtractionJobExecutor
from core.application.identity_service import IdentityService
from core.application.policy_review import PolicyReviewService
from core.application.policy_revisions import PolicyRevisionService
from core.application.policy_services import PolicyPersistenceService, PolicyQueryService
from core.application.portfolio import PortfolioService
from core.application.telemetry_queries import TelemetryQueryService
from core.application.usage_service import UsageService
from core.audit import AuditService
from core.coi_draft_operations import COIDraftOperationService
from core.database import Base, Policy, create_engine
from core.extraction_contract import get_extraction_config
from core.extraction_service import ExtractionService
from core.gmail_credentials import GmailCredentialService
from core.platform import AppRuntime, RuntimeSettings
from core.telemetry import TelemetryService
from integrations.bitrix import BitrixPremiumImportService


def test_runtime_settings_parse_env_values():
    settings = RuntimeSettings.from_env(
        {
            "GEMINI_API_KEY": " key ",
            "GMAIL_TOKEN_ENCRYPTION_KEY": " secret ",
            "BITRIX_WEBHOOK_URL": " https://example.bitrix24.com/rest/1/token/ ",
            "BITRIX_SYNC_INTERVAL_HOURS": "12",
            "ADMIN_EMAILS": "a@example.com, b@example.com ,,",
            "AUTO_APPROVED_DOMAINS": "example.com,agency.test",
            "AUDIT_RETENTION_DAYS": "14",
            "EVENT_RETENTION_DAYS": "7",
            "COI_HOLDERS_PATH": ".migration_work/runtime/holders.json",
        }
    )

    assert settings.gemini_api_key == "key"
    assert settings.gmail_token_encryption_key == "secret"
    assert settings.bitrix_webhook_url == "https://example.bitrix24.com/rest/1/token/"
    assert settings.bitrix_sync_interval_hours == 12
    assert settings.admin_emails == ("a@example.com", "b@example.com")
    assert settings.auto_approved_domains == ("example.com", "agency.test")
    assert settings.audit_retention_days == 14
    assert settings.event_retention_days == 7
    assert settings.coi_holders_path.as_posix() == ".migration_work/runtime/holders.json"


def test_extraction_defaults_to_openai_luna_and_selects_openai_key(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "openai-runtime-key")
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-runtime-key")

    settings = RuntimeSettings.from_env({"OPENAI_API_KEY": "openai-runtime-key"})
    assert settings.extraction_config.provider == "openai"
    assert settings.extraction_config.extraction_model == "gpt-6-luna"
    assert settings.extraction_config.routing_model == "gpt-6-luna"
    assert settings.extraction_config.thinking_level == "none"

    executor = ExtractionJobExecutor(None, InMemoryArtifactStore())
    assert executor.api_key == "openai-runtime-key"


def test_extraction_gemini_config_selects_gemini_key(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "openai-runtime-key")
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-runtime-key")

    config = get_extraction_config({"EXTRACTION_PROVIDER": "gemini"})
    executor = ExtractionJobExecutor(None, InMemoryArtifactStore(), model_config=config)
    assert executor.api_key == "gemini-runtime-key"


def test_runtime_settings_falls_back_to_app_event_retention_days():
    settings = RuntimeSettings.from_env({"APP_EVENT_RETENTION_DAYS": "45"})
    assert settings.event_retention_days == 45


def test_runtime_session_scope_commits_and_closes():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    runtime = AppRuntime(engine=engine, settings=RuntimeSettings())

    with runtime.session_scope() as session:
        session.add(Policy(policy_number="P-1", insured_name="Ada Test"))

    with runtime.session_scope() as session:
        assert session.query(Policy).filter_by(policy_number="P-1").one().insured_name == "Ada Test"


def test_runtime_session_scope_rolls_back_on_error():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    runtime = AppRuntime(engine=engine, settings=RuntimeSettings())

    with pytest.raises(RuntimeError):
        with runtime.session_scope() as session:
            session.add(Policy(policy_number="P-2", insured_name="Rollback Test"))
            raise RuntimeError("abort")

    with runtime.session_scope() as session:
        assert session.query(Policy).filter_by(policy_number="P-2").one_or_none() is None


def test_runtime_service_factories(mock_db_session):
    runtime = AppRuntime(engine=mock_db_session.get_bind(), settings=RuntimeSettings())

    assert isinstance(runtime.policy_queries(mock_db_session), PolicyQueryService)
    assert isinstance(runtime.policy_persistence(mock_db_session), PolicyPersistenceService)
    assert isinstance(runtime.policy_revisions(mock_db_session), PolicyRevisionService)
    assert isinstance(runtime.policy_review(mock_db_session), PolicyReviewService)
    assert isinstance(runtime.extraction(mock_db_session), ExtractionService)
    assert isinstance(runtime.portfolio(mock_db_session), PortfolioService)
    assert isinstance(runtime.identity(mock_db_session), IdentityService)
    assert isinstance(runtime.database_reports(mock_db_session), DatabaseReportService)
    assert isinstance(runtime.coi_workflow(mock_db_session), COIWorkflowService)
    assert isinstance(
        runtime.gmail_credentials(
            mock_db_session,
            encryption_key=Fernet.generate_key().decode("ascii"),
        ),
        GmailCredentialService,
    )
    assert isinstance(runtime.coi_draft_operations(mock_db_session), COIDraftOperationService)
    assert isinstance(runtime.coi_delivery(mock_db_session), COIDeliveryService)
    assert isinstance(runtime.admin(mock_db_session), AdminService)
    assert isinstance(runtime.audit(mock_db_session), AuditService)
    assert isinstance(runtime.telemetry(mock_db_session), TelemetryService)
    assert isinstance(runtime.telemetry_queries(mock_db_session), TelemetryQueryService)
    assert isinstance(runtime.usage(mock_db_session), UsageService)
    assert isinstance(runtime.bitrix_premium_import(mock_db_session), BitrixPremiumImportService)
    assert isinstance(runtime.bitrix_sync(mock_db_session), BitrixSyncService)


def test_runtime_bitrix_client_prefers_settings_over_session_override(mock_db_session):
    settings = RuntimeSettings.from_env(
        {"BITRIX_WEBHOOK_URL": "https://configured.example/rest/1/token/"}
    )
    runtime = AppRuntime(engine=mock_db_session.get_bind(), settings=settings)
    client = runtime.bitrix_client(session_override="https://session.example/rest/1/token/")
    assert client.webhook_url == "https://configured.example/rest/1/token"


def test_runtime_bitrix_client_uses_session_override_when_unconfigured(mock_db_session):
    runtime = AppRuntime(
        engine=mock_db_session.get_bind(),
        settings=RuntimeSettings(),
    )
    client = runtime.bitrix_client(session_override="https://session.example/rest/1/token/")
    assert client.webhook_url == "https://session.example/rest/1/token"
