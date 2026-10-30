from __future__ import annotations

from datetime import timedelta

from core import business_time
from core.application.job_dispatch import CeleryJobDispatcher, InlineJobDispatcher
from core.application.report_jobs import ReportJobService
from core.audit import AuditActor
from core.database import AppUser, Job, JobOutbox, Policy, init_db
from core.platform.runtime import AppRuntime
from core.platform.unit_of_work import UnitOfWork
from worker.celery_app import celery_app
from worker.tasks import execute_job


def _seed(engine):
    with UnitOfWork(engine) as uow:
        user = AppUser(email="celery@example.com", role="user", status="approved")
        uow.session.add(user)
        uow.session.add(
            Policy(
                policy_number="CELERY-1",
                insured_name="Celery Insured",
                carrier_name="Carrier",
                expiration_date=business_time.today() + timedelta(days=10),
            )
        )
        uow.commit()
        return int(user.id)


def test_celery_execute_job_task_runs_eagerly(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "celery-jobs.db"))
    user_id = _seed(engine)
    actor = AuditActor(user_id=user_id, email="celery@example.com", role="user")
    runtime = AppRuntime(engine=engine)
    monkeypatch.setattr("core.platform.runtime.AppRuntime", lambda: runtime)
    celery_app.conf.task_always_eager = True

    with UnitOfWork(engine) as uow:
        created = ReportJobService(uow.session, actor=actor).create_expiring_policies_job(
            days=30,
            report_format="csv",
            idempotency_key="celery-eager-1",
        )
        uow.commit()

    assert execute_job(str(created.snapshot.job_id)) is True
    with UnitOfWork(engine) as uow:
        job = uow.session.query(Job).filter(Job.idempotency_key == "celery-eager-1").one()
        assert job.status == "succeeded"


def test_celery_dispatcher_claims_outbox_then_publishes(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "celery-dispatch.db"))
    user_id = _seed(engine)
    actor = AuditActor(user_id=user_id, email="celery@example.com", role="user")
    published: list[str] = []

    class FakeTask:
        def delay(self, job_uuid: str):
            published.append(job_uuid)

    monkeypatch.setattr("worker.tasks.execute_job", FakeTask())
    with UnitOfWork(engine) as uow:
        created = ReportJobService(uow.session, actor=actor).create_expiring_policies_job(
            days=30,
            report_format="csv",
            idempotency_key="celery-dispatch-1",
        )
        uow.commit()

    assert CeleryJobDispatcher(engine).dispatch(str(created.snapshot.job_id)) is True
    assert published == [str(created.snapshot.job_id)]
    with UnitOfWork(engine) as uow:
        message = uow.session.query(JobOutbox).one()
        assert message.status == "dispatched"
        assert message.lease_token is None


def test_inline_dispatcher_wraps_outbox_drainer(tmp_path):
    engine = init_db(str(tmp_path / "inline-dispatch.db"))
    runtime = AppRuntime(engine=engine)
    dispatcher = InlineJobDispatcher(runtime.inline_outbox_drainer())
    assert isinstance(dispatcher, InlineJobDispatcher)


def test_celery_task_time_limits_nest_inside_the_job_lease(monkeypatch):
    import pytest

    from core.application.job_operations import DEFAULT_JOB_LEASE_SECONDS
    from worker.celery_app import _task_time_limits

    soft = celery_app.conf.task_soft_time_limit
    hard = celery_app.conf.task_time_limit
    assert (soft, hard) == (600, 660)
    assert soft < hard < DEFAULT_JOB_LEASE_SECONDS

    monkeypatch.setenv("CELERY_TASK_SOFT_TIME_LIMIT", "100")
    monkeypatch.setenv("CELERY_TASK_TIME_LIMIT", "50")
    assert _task_time_limits() == (100, 160)

    monkeypatch.setenv("CELERY_TASK_TIME_LIMIT", str(DEFAULT_JOB_LEASE_SECONDS))
    with pytest.raises(RuntimeError, match="job lease"):
        _task_time_limits()
