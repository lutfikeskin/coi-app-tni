from __future__ import annotations

from datetime import date, timedelta

from core.application.artifact_storage import InMemoryArtifactStore
from core.application.artifact_storage_fs import FileSystemArtifactStore
from core.application.report_jobs import InlineOutboxDrainer, ReportJobExecutor, ReportJobService
from core.audit import AuditActor
from core.database import Artifact, AppUser, Job, JobOutbox, Policy, init_db
from core.platform.unit_of_work import UnitOfWork


def _seed(engine):
    with UnitOfWork(engine) as uow:
        user = AppUser(email="operator@example.com", role="user", status="approved")
        uow.session.add(user)
        uow.session.add(
            Policy(
                policy_number="JOB-1",
                insured_name="Job Insured",
                carrier_name="Carrier",
                expiration_date=date.today() + timedelta(days=10),
            )
        )
        uow.commit()
        return int(user.id)


def test_report_job_persists_uuid_only_outbox_and_executes_once(tmp_path):
    engine = init_db(str(tmp_path / "report-jobs.db"))
    user_id = _seed(engine)
    actor = AuditActor(user_id=user_id, email="operator@example.com", role="user")
    store = InMemoryArtifactStore()

    with UnitOfWork(engine) as uow:
        created = ReportJobService(uow.session, actor=actor).create_expiring_policies_job(
            days=30,
            report_format="csv",
            idempotency_key="report-job-1",
        )
        uow.commit()
    with UnitOfWork(engine) as uow:
        job = uow.session.query(Job).one()
        outbox = uow.session.query(JobOutbox).one()
        assert outbox.payload_json == {"version": 1, "job_id": job.job_uuid}
        assert created.snapshot.job_id.hex == job.job_uuid.replace("-", "")

    drainer = InlineOutboxDrainer(engine, ReportJobExecutor(engine, store))
    assert drainer.drain_job(str(created.snapshot.job_id)) is True
    assert drainer.drain_job(str(created.snapshot.job_id)) is False

    with UnitOfWork(engine) as uow:
        job = uow.session.query(Job).one()
        artifact = uow.session.query(Artifact).one()
        assert job.status == "succeeded"
        assert job.attempt_count == 1
        assert artifact.filename == "expiring_policies_30d.csv"
        assert artifact.storage_backend == "memory"
        assert store.get(artifact.storage_key).startswith(b"policy_number")


def test_report_job_writes_filesystem_artifacts(tmp_path):
    engine = init_db(str(tmp_path / "report-jobs-fs.db"))
    user_id = _seed(engine)
    actor = AuditActor(user_id=user_id, email="operator@example.com", role="user")
    store = FileSystemArtifactStore(tmp_path / "artifacts")

    with UnitOfWork(engine) as uow:
        created = ReportJobService(uow.session, actor=actor).create_expiring_policies_job(
            days=30,
            report_format="csv",
            idempotency_key="report-job-fs-1",
        )
        uow.commit()

    assert InlineOutboxDrainer(engine, ReportJobExecutor(engine, store)).drain_job(
        str(created.snapshot.job_id)
    )
    with UnitOfWork(engine) as uow:
        artifact = uow.session.query(Artifact).one()
        assert artifact.storage_backend == "filesystem"
        assert store.get(artifact.storage_key).startswith(b"policy_number")


def test_report_job_idempotency_and_failure_leave_one_terminal_job(tmp_path):
    engine = init_db(str(tmp_path / "report-job-failure.db"))
    user_id = _seed(engine)
    actor = AuditActor(user_id=user_id, email="operator@example.com", role="user")
    with UnitOfWork(engine) as uow:
        service = ReportJobService(uow.session, actor=actor)
        first = service.create_expiring_policies_job(
            days=30,
            report_format="xlsx",
            idempotency_key="same-key",
        )
        second = service.create_expiring_policies_job(
            days=30,
            report_format="xlsx",
            idempotency_key="same-key",
        )
        uow.commit()
    assert first.created is True
    assert second.created is False
    assert first.snapshot.job_id == second.snapshot.job_id

    store = InMemoryArtifactStore(fail_operations=("put",))
    drainer = InlineOutboxDrainer(engine, ReportJobExecutor(engine, store))
    assert drainer.drain_job(str(first.snapshot.job_id)) is False
    with UnitOfWork(engine) as uow:
        assert uow.session.query(Job).one().status == "failed"
        assert uow.session.query(Artifact).count() == 0
