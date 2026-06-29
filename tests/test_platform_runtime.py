from __future__ import annotations

import pytest

from core.application.admin_service import AdminService
from core.application.backup_service import BackupService
from core.application.coi_workflow import COIWorkflowService
from core.application.policy_services import PolicyPersistenceService, PolicyQueryService
from core.application.policy_review import PolicyReviewService
from core.application.portfolio import PortfolioService
from core.audit import AuditService
from core.database import Base, Policy, create_engine
from core.platform import AppRuntime, RuntimeSettings
from core.services import UsageService
from core.telemetry import TelemetryService


def test_runtime_settings_parse_env_values():
    settings = RuntimeSettings.from_env(
        {
            "GEMINI_API_KEY": " key ",
            "GMAIL_TOKEN_ENCRYPTION_KEY": " secret ",
            "ADMIN_EMAILS": "a@example.com, b@example.com ,,",
            "AUTO_APPROVED_DOMAINS": "example.com,agency.test",
            "AUDIT_RETENTION_DAYS": "14",
            "EVENT_RETENTION_DAYS": "7",
        }
    )

    assert settings.gemini_api_key == "key"
    assert settings.gmail_token_encryption_key == "secret"
    assert settings.admin_emails == ("a@example.com", "b@example.com")
    assert settings.auto_approved_domains == ("example.com", "agency.test")
    assert settings.audit_retention_days == 14
    assert settings.event_retention_days == 7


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
    assert isinstance(runtime.policy_review(mock_db_session), PolicyReviewService)
    assert isinstance(runtime.portfolio(mock_db_session), PortfolioService)
    assert isinstance(runtime.coi_workflow(mock_db_session), COIWorkflowService)
    assert isinstance(runtime.admin(mock_db_session), AdminService)
    assert isinstance(runtime.backup(mock_db_session), BackupService)
    assert isinstance(runtime.audit(mock_db_session), AuditService)
    assert isinstance(runtime.telemetry(mock_db_session), TelemetryService)
    assert isinstance(runtime.usage(mock_db_session), UsageService)
