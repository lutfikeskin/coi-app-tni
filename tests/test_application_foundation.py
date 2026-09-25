from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import create_engine

from core.application.authorization import Capability, UserRole, capabilities_for_role
from core.application.context import RequestContext
from core.application.dto import (
    ArtifactDescriptor,
    ArtifactStatus,
    JobSnapshot,
    JobStatus,
    PageResult,
)
from core.application.errors import FieldError, StaleVersionError
from core.audit import AuditActor
from core.database import Base, Policy
from core.platform.runtime import AppRuntime
from core.platform.unit_of_work import UnitOfWork


def _engine():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return engine


def test_unit_of_work_requires_explicit_commit():
    engine = _engine()

    with UnitOfWork(engine) as uow:
        uow.session.add(Policy(policy_number="UOW-ROLLBACK", insured_name="Rollback"))

    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(Policy).filter_by(policy_number="UOW-ROLLBACK").one_or_none() is None
        )


def test_unit_of_work_explicit_commit_persists_and_closes():
    engine = _engine()
    uow = UnitOfWork(engine)

    with uow:
        uow.session.add(Policy(policy_number="UOW-COMMIT", insured_name="Commit"))
        uow.commit()
        assert uow.committed is True

    with pytest.raises(RuntimeError, match="not active"):
        _ = uow.session

    with UnitOfWork(engine) as verification:
        policy = verification.session.query(Policy).filter_by(policy_number="UOW-COMMIT").one()
        assert str(policy.insured_name) == "Commit"


def test_unit_of_work_rolls_back_on_exception():
    engine = _engine()

    with pytest.raises(RuntimeError, match="abort"):
        with UnitOfWork(engine) as uow:
            uow.session.add(Policy(policy_number="UOW-ERROR", insured_name="Error"))
            raise RuntimeError("abort")

    with UnitOfWork(engine) as verification:
        assert (
            verification.session.query(Policy).filter_by(policy_number="UOW-ERROR").one_or_none()
            is None
        )


def test_runtime_creates_unit_of_work():
    runtime = AppRuntime(engine=_engine())

    with runtime.unit_of_work() as uow:
        assert uow.session.bind is runtime.engine


def test_role_normalization_and_capability_defaults():
    assert UserRole.normalize("user") is UserRole.OPERATOR
    assert Capability.POLICY_READ in capabilities_for_role(UserRole.OPERATOR)
    assert Capability.DATABASE_EXPORT in capabilities_for_role(UserRole.OPERATOR)
    assert Capability.AUDIT_READ not in capabilities_for_role(UserRole.OPERATOR)
    assert Capability.AUDIT_READ in capabilities_for_role(UserRole.ADMIN)
    assert capabilities_for_role(UserRole.PENDING) == frozenset()


def test_request_context_preserves_legacy_actor_fields_and_adds_capabilities():
    actor = AuditActor(user_id=7, email="USER@EXAMPLE.COM", role="user")
    recent_auth = datetime.now(UTC)

    context = RequestContext.from_actor(
        actor,
        correlation_id="corr-1",
        request_id="req-1",
        recent_authenticated_at=recent_auth,
    )

    assert context.actor == actor
    assert context.user_id == 7
    assert context.user_email == "user@example.com"
    assert context.role is UserRole.OPERATOR
    assert context.is_admin is False
    assert context.request_id == "req-1"
    assert context.correlation_id == "corr-1"
    assert context.recent_authenticated_at == recent_auth
    assert context.has_capability(Capability.POLICY_WRITE)
    assert not context.has_capability(Capability.ADMIN_USERS)


def test_request_context_admin_and_system_capabilities():
    admin = RequestContext.from_actor(
        AuditActor(user_id=1, email="admin@example.com", role="admin")
    )
    system = RequestContext.system(correlation_id="job-1")

    assert admin.is_admin is True
    assert admin.role is UserRole.ADMIN
    assert admin.has_capability(Capability.ADMIN_RETENTION)
    assert system.role is UserRole.SYSTEM
    assert system.has_capability(Capability.ADMIN_RETENTION)


def test_application_error_contains_safe_structured_fields():
    error = StaleVersionError(
        "The policy changed while you were editing it.",
        field_errors=[FieldError(field="version", message="Reload the current version.")],
    )

    assert str(error) == "The policy changed while you were editing it."
    assert error.error_code == "resource.stale_version"
    assert error.field_errors == (
        FieldError(field="version", message="Reload the current version."),
    )


def test_page_result_calculates_navigation():
    result = PageResult(items=("a", "b"), page=2, page_size=2, total_items=5)

    assert result.total_pages == 3
    assert result.has_previous is True
    assert result.has_next is True


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"page": 0, "page_size": 10, "total_items": 0}, "page must be at least 1"),
        ({"page": 1, "page_size": 0, "total_items": 0}, "page_size must be at least 1"),
        ({"page": 1, "page_size": 10, "total_items": -1}, "total_items cannot be negative"),
    ],
)
def test_page_result_rejects_invalid_bounds(kwargs, message):
    with pytest.raises(ValueError, match=message):
        PageResult(items=(), **kwargs)


def test_job_and_artifact_descriptors_are_detached_and_validated():
    now = datetime.now(UTC)
    job_id = uuid4()
    job = JobSnapshot(
        job_id=job_id,
        job_type="report.generate",
        status=JobStatus.RUNNING,
        created_at=now,
        updated_at=now,
        progress_current=2,
        progress_total=4,
    )
    artifact = ArtifactDescriptor(
        artifact_id=uuid4(),
        kind="report",
        status=ArtifactStatus.READY,
        content_type="application/pdf",
        filename="report.pdf",
        byte_count=100,
        sha256="a" * 64,
        created_at=now,
        expires_at=now + timedelta(minutes=15),
        job_id=job_id,
    )

    assert job.progress_percent == 50
    assert job.status.is_terminal is False
    assert artifact.is_expired(now) is False


def test_operation_descriptors_reject_invalid_values():
    now = datetime.now(UTC)

    with pytest.raises(ValueError, match="progress_current cannot exceed"):
        JobSnapshot(
            job_id=uuid4(),
            job_type="test",
            status=JobStatus.RUNNING,
            created_at=now,
            updated_at=now,
            progress_current=2,
            progress_total=1,
        )

    with pytest.raises(ValueError, match="sha256"):
        ArtifactDescriptor(
            artifact_id=uuid4(),
            kind="pdf",
            status=ArtifactStatus.READY,
            content_type="application/pdf",
            filename="document.pdf",
            byte_count=1,
            sha256="invalid",
            created_at=now,
        )
