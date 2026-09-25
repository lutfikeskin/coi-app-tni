from __future__ import annotations

import pytest

from core.application.admin_service import AdminService
from core.application.authorization import Capability, capabilities_for_role, require_capability
from core.application.context import RequestContext
from core.application.errors import ForbiddenError
from core.audit import AuditActor, AuditEvent
from core.platform.runtime import AppRuntime


def _operator_context() -> RequestContext:
    return RequestContext.from_actor(
        AuditActor(user_id=10, email="operator@example.com", role="user")
    )


def _admin_context() -> RequestContext:
    return RequestContext.from_actor(AuditActor(user_id=1, email="admin@example.com", role="admin"))


def test_require_capability_rejects_missing_context_and_operator_admin_action():
    for context in (None, _operator_context()):
        with pytest.raises(ForbiddenError) as exc_info:
            require_capability(context, Capability.ADMIN_USERS)
        assert exc_info.value.error_code == "auth.missing_capability"

    require_capability(_admin_context(), Capability.ADMIN_USERS)
    require_capability(RequestContext.system(correlation_id="job-1"), Capability.ADMIN_USERS)


def test_evaluation_corpus_write_is_admin_only_by_default():
    assert Capability.EVALUATION_CORPUS_WRITE in capabilities_for_role("admin")
    assert Capability.EVALUATION_CORPUS_WRITE not in capabilities_for_role("operator")


def test_admin_service_rejects_operator_for_sensitive_actions(mock_db_session):
    service = AdminService(mock_db_session, context=_operator_context())

    with pytest.raises(ForbiddenError):
        service.reset_daily_usage_meter()
    with pytest.raises(ForbiddenError):
        service.user_approval_overview("operator@example.com")
    with pytest.raises(ForbiddenError):
        service.record_api_key_updated()
    with pytest.raises(ForbiddenError):
        service.purge_telemetry(retention_days=30)
    with pytest.raises(ForbiddenError):
        service.purge_audit(retention_days=30)


def test_admin_service_accepts_admin_context_and_derives_audit_actor(mock_db_session):
    context = _admin_context()
    service = AdminService(mock_db_session, context=context)

    result = service.record_api_key_updated()

    assert result.success is True
    event = mock_db_session.query(AuditEvent).filter_by(action="admin.api_key_updated").one()
    assert event.actor_email == "admin@example.com"


def test_admin_service_without_a_context_is_refused(mock_db_session):
    with pytest.raises(ForbiddenError):
        AdminService(mock_db_session).purge_audit(retention_days=365, record_when_empty=False)


def test_admin_service_accepts_the_system_context_for_background_work(mock_db_session):
    context = RequestContext.system(correlation_id="job-1")

    result = AdminService(mock_db_session, context=context).purge_audit(
        retention_days=365,
        record_when_empty=False,
    )

    assert result.success is True


def test_runtime_passes_request_context_to_sensitive_services(mock_db_session):
    context = _admin_context()
    runtime = AppRuntime(engine=mock_db_session.get_bind())

    admin_service = runtime.admin(mock_db_session, context=context)

    assert admin_service.context is context
    assert admin_service.actor == context.actor
