from __future__ import annotations

from datetime import timedelta

import pytest

from core import business_time
from core.application.artifact_storage import InMemoryArtifactStore
from core.application.artifact_storage_fs import FileSystemArtifactStore
from core.application.dto.operations import JobStatus
from core.application.errors import (
    OperationNotCancellableError,
    OperationNotRetryableError,
    ResourceNotFoundError,
)
from core.application.job_operations import JobOperationsService
from core.application.report_jobs import InlineOutboxDrainer, ReportJobExecutor, ReportJobService
from core.audit import AuditActor
from core.database import AppUser, Artifact, AuditEvent, Customer, Job, JobOutbox, Policy, init_db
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
                expiration_date=business_time.today() + timedelta(days=10),
            )
        )
        uow.commit()
        return int(user.id)


def _seed_with_customer(engine):
    user_id = _seed(engine)
    with UnitOfWork(engine) as uow:
        uow.session.add(Customer(full_name="Directory Customer LLC"))
        uow.commit()
    return user_id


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


def test_cancel_queued_job_is_immediate(tmp_path):
    engine = init_db(str(tmp_path / "report-cancel-queued.db"))
    user_id = _seed(engine)
    actor = AuditActor(user_id=user_id, email="operator@example.com", role="user")
    with UnitOfWork(engine) as uow:
        created = ReportJobService(uow.session, actor=actor).create_expiring_policies_job(
            days=30,
            report_format="csv",
            idempotency_key="cancel-queued-1",
        )
        snapshot = ReportJobService(uow.session, actor=actor).request_cancel(
            str(created.snapshot.job_id)
        )
        uow.commit()
    assert snapshot.status == JobStatus.CANCELLED
    with UnitOfWork(engine) as uow:
        job = uow.session.query(Job).one()
        assert job.status == "cancelled"
        assert job.cancellation_requested is True
        assert (
            uow.session.query(AuditEvent).filter_by(action="database.report_job_cancelled").count()
            == 1
        )


def test_cancel_running_sets_cancelling(tmp_path):
    engine = init_db(str(tmp_path / "report-cancel-running.db"))
    user_id = _seed(engine)
    actor = AuditActor(user_id=user_id, email="operator@example.com", role="user")
    with UnitOfWork(engine) as uow:
        created = ReportJobService(uow.session, actor=actor).create_expiring_policies_job(
            days=30,
            report_format="csv",
            idempotency_key="cancel-running-1",
        )
        job_uuid = str(created.snapshot.job_id)
        claim = JobOperationsService(uow.session, actor=actor).claim(
            job_uuid, lease_owner="worker-test"
        )
        uow.commit()
    assert claim is not None
    with UnitOfWork(engine) as uow:
        snapshot = ReportJobService(uow.session, actor=actor).request_cancel(job_uuid)
        uow.commit()
    assert snapshot.status == JobStatus.CANCELLING
    assert snapshot.cancellation_requested is True


def test_executor_cancels_when_flag_set_before_generation(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "report-cancel-exec.db"))
    user_id = _seed(engine)
    actor = AuditActor(user_id=user_id, email="operator@example.com", role="user")
    store = InMemoryArtifactStore()
    with UnitOfWork(engine) as uow:
        created = ReportJobService(uow.session, actor=actor).create_expiring_policies_job(
            days=30,
            report_format="csv",
            idempotency_key="cancel-exec-1",
        )
        job_uuid = str(created.snapshot.job_id)
        uow.commit()

    original_claim = JobOperationsService.claim

    def claim_and_flag(self, job_uuid, *, lease_owner, lease_seconds=300):
        claimed = original_claim(
            self, job_uuid, lease_owner=lease_owner, lease_seconds=lease_seconds
        )
        if claimed is not None:
            self.session.query(Job).filter(Job.job_uuid == job_uuid).update(
                {
                    Job.cancellation_requested: True,
                    Job.status: JobStatus.CANCELLING.value,
                },
                synchronize_session=False,
            )
            self.session.flush()
        return claimed

    monkeypatch.setattr(JobOperationsService, "claim", claim_and_flag)
    assert ReportJobExecutor(engine, store).execute(job_uuid) is True
    with UnitOfWork(engine) as uow:
        job = uow.session.query(Job).one()
        assert job.status == "cancelled"
        assert uow.session.query(Artifact).count() == 0


def test_retry_failed_creates_new_job(tmp_path):
    engine = init_db(str(tmp_path / "report-retry.db"))
    user_id = _seed(engine)
    actor = AuditActor(user_id=user_id, email="operator@example.com", role="user")
    store = InMemoryArtifactStore(fail_operations=("put",))
    with UnitOfWork(engine) as uow:
        created = ReportJobService(uow.session, actor=actor).create_expiring_policies_job(
            days=30,
            report_format="csv",
            idempotency_key="retry-source-1",
        )
        uow.commit()
    assert (
        InlineOutboxDrainer(engine, ReportJobExecutor(engine, store)).drain_job(
            str(created.snapshot.job_id)
        )
        is False
    )
    with UnitOfWork(engine) as uow:
        retried = ReportJobService(uow.session, actor=actor).retry_failed_job(
            str(created.snapshot.job_id)
        )
        uow.commit()
    assert retried.created is True
    assert retried.snapshot.job_id != created.snapshot.job_id
    with UnitOfWork(engine) as uow:
        assert uow.session.query(Job).count() == 2
        assert (
            uow.session.query(AuditEvent)
            .filter_by(action="database.report_job_retry_requested")
            .count()
            == 1
        )


@pytest.mark.parametrize(
    ("create", "arguments"),
    [
        ("create_expiring_policies_job", {"days": 60, "carrier": "Carrier"}),
        ("create_additional_interests_job", {"name": "Acme", "interest_type": "Lienholder"}),
        (
            "create_certificate_issuances_job",
            {"date_from": "2026-09-01", "date_to": "2026-09-30"},
        ),
    ],
)
def test_retry_keeps_the_report_options(tmp_path, create, arguments):
    engine = init_db(str(tmp_path / "report-retry-options.db"))
    user_id = _seed(engine)
    actor = AuditActor(user_id=user_id, email="operator@example.com", role="user")
    store = InMemoryArtifactStore(fail_operations=("put",))
    with UnitOfWork(engine) as uow:
        created = getattr(ReportJobService(uow.session, actor=actor), create)(
            report_format="csv", idempotency_key="retry-options-1", **arguments
        )
        uow.commit()
    job_uuid = str(created.snapshot.job_id)
    assert (
        InlineOutboxDrainer(engine, ReportJobExecutor(engine, store)).drain_job(job_uuid) is False
    )
    with UnitOfWork(engine) as uow:
        retried = ReportJobService(uow.session, actor=actor).retry_failed_job(job_uuid)
        uow.commit()
    with UnitOfWork(engine) as uow:
        source, again = (
            uow.session.query(Job).filter_by(job_uuid=str(job_id)).one()
            for job_id in (created.snapshot.job_id, retried.snapshot.job_id)
        )
        assert again.job_type == source.job_type
        assert again.request_json == source.request_json


def test_every_report_job_type_has_a_recent_exports_label():
    from core.application.report_jobs import SUPPORTED_REPORT_JOB_TYPES
    from web.presenters.database import _REPORT_JOB_KINDS

    assert set(_REPORT_JOB_KINDS) == SUPPORTED_REPORT_JOB_TYPES


def test_retry_ambiguous_is_rejected(tmp_path):
    engine = init_db(str(tmp_path / "report-retry-ambiguous.db"))
    user_id = _seed(engine)
    actor = AuditActor(user_id=user_id, email="operator@example.com", role="user")
    with UnitOfWork(engine) as uow:
        created = ReportJobService(uow.session, actor=actor).create_expiring_policies_job(
            days=30,
            report_format="csv",
            idempotency_key="retry-ambiguous-1",
        )
        job = uow.session.query(Job).one()
        job.status = JobStatus.AMBIGUOUS.value
        uow.commit()
        job_uuid = str(created.snapshot.job_id)
    with UnitOfWork(engine) as uow:
        with pytest.raises(OperationNotRetryableError):
            ReportJobService(uow.session, actor=actor).retry_failed_job(job_uuid)


def test_wrong_actor_cannot_cancel(tmp_path):
    engine = init_db(str(tmp_path / "report-cancel-authz.db"))
    with UnitOfWork(engine) as uow:
        owner = AppUser(email="owner@example.com", role="user", status="approved")
        other = AppUser(email="other@example.com", role="user", status="approved")
        uow.session.add_all([owner, other])
        uow.session.add(
            Policy(
                policy_number="JOB-AUTHZ",
                insured_name="Insured",
                carrier_name="Carrier",
                expiration_date=business_time.today() + timedelta(days=5),
            )
        )
        uow.commit()
        owner_actor = AuditActor(user_id=int(owner.id), email=owner.email, role=owner.role)
        other_actor = AuditActor(user_id=int(other.id), email=other.email, role=other.role)
    with UnitOfWork(engine) as uow:
        created = ReportJobService(uow.session, actor=owner_actor).create_expiring_policies_job(
            days=30,
            report_format="csv",
            idempotency_key="cancel-authz-1",
        )
        uow.commit()
        job_uuid = str(created.snapshot.job_id)
    with UnitOfWork(engine) as uow:
        with pytest.raises(ResourceNotFoundError):
            ReportJobService(uow.session, actor=other_actor).request_cancel(job_uuid)
    with UnitOfWork(engine) as uow:
        ReportJobService(uow.session, actor=owner_actor).request_cancel(job_uuid)
        uow.commit()
    with UnitOfWork(engine) as uow:
        with pytest.raises(OperationNotCancellableError):
            ReportJobService(uow.session, actor=owner_actor).request_cancel(job_uuid)


def test_customer_directory_job_executes_and_produces_artifact(tmp_path):
    engine = init_db(str(tmp_path / "report-customer-directory.db"))
    user_id = _seed_with_customer(engine)
    actor = AuditActor(user_id=user_id, email="operator@example.com", role="user")
    store = InMemoryArtifactStore()

    with UnitOfWork(engine) as uow:
        created = ReportJobService(uow.session, actor=actor).create_customer_directory_job(
            report_format="csv",
            idempotency_key="customer-dir-job-1",
        )
        uow.commit()
    with UnitOfWork(engine) as uow:
        job = uow.session.query(Job).one()
        assert job.job_type == "database.customer_directory"
        assert job.request_json == {"report_format": "csv"}

    assert InlineOutboxDrainer(engine, ReportJobExecutor(engine, store)).drain_job(
        str(created.snapshot.job_id)
    )
    with UnitOfWork(engine) as uow:
        job = uow.session.query(Job).one()
        artifact = uow.session.query(Artifact).one()
        assert job.status == "succeeded"
        assert artifact.filename == "customer_directory.csv"
        content = store.get(artifact.storage_key)
        assert content.startswith(b"full_name")
        assert b"Directory Customer LLC" in content


def test_customer_directory_job_cancel_and_retry(tmp_path):
    engine = init_db(str(tmp_path / "report-customer-directory-cancel.db"))
    user_id = _seed_with_customer(engine)
    actor = AuditActor(user_id=user_id, email="operator@example.com", role="user")
    with UnitOfWork(engine) as uow:
        created = ReportJobService(uow.session, actor=actor).create_customer_directory_job(
            report_format="xlsx",
            idempotency_key="customer-dir-cancel-1",
        )
        snapshot = ReportJobService(uow.session, actor=actor).request_cancel(
            str(created.snapshot.job_id)
        )
        uow.commit()
    assert snapshot.status == JobStatus.CANCELLED

    with UnitOfWork(engine) as uow:
        retried = ReportJobService(uow.session, actor=actor).retry_failed_job(
            str(created.snapshot.job_id)
        )
        uow.commit()
    assert retried.created is True
    assert retried.snapshot.job_id != created.snapshot.job_id
    with UnitOfWork(engine) as uow:
        jobs = uow.session.query(Job).order_by(Job.id).all()
        assert len(jobs) == 2
        assert jobs[1].job_type == "database.customer_directory"
        assert jobs[1].request_json == {"report_format": "xlsx"}


def test_customer_directory_wrong_actor_isolation(tmp_path):
    engine = init_db(str(tmp_path / "report-customer-directory-authz.db"))
    with UnitOfWork(engine) as uow:
        owner = AppUser(email="owner@example.com", role="user", status="approved")
        other = AppUser(email="other@example.com", role="user", status="approved")
        uow.session.add_all([owner, other, Customer(full_name="Authz Customer")])
        uow.commit()
        owner_actor = AuditActor(user_id=int(owner.id), email=owner.email, role=owner.role)
        other_actor = AuditActor(user_id=int(other.id), email=other.email, role=other.role)
    with UnitOfWork(engine) as uow:
        created = ReportJobService(uow.session, actor=owner_actor).create_customer_directory_job(
            report_format="csv",
            idempotency_key="customer-dir-authz-1",
        )
        uow.commit()
        job_uuid = str(created.snapshot.job_id)
    with UnitOfWork(engine) as uow:
        assert ReportJobService(uow.session, actor=other_actor).detail(job_uuid) is None
        with pytest.raises(ResourceNotFoundError):
            ReportJobService(uow.session, actor=other_actor).request_cancel(job_uuid)
        with pytest.raises(ResourceNotFoundError):
            ReportJobService(uow.session, actor=other_actor).retry_failed_job(job_uuid)


def test_full_policy_database_job_executes_xlsx_and_csv_zip(tmp_path):
    engine = init_db(str(tmp_path / "report-full-policy-db.db"))
    user_id = _seed(engine)
    actor = AuditActor(user_id=user_id, email="operator@example.com", role="user")
    store = InMemoryArtifactStore()

    with UnitOfWork(engine) as uow:
        created = ReportJobService(uow.session, actor=actor).create_full_policy_database_job(
            report_format="xlsx",
            idempotency_key="full-db-job-xlsx",
        )
        uow.commit()
    with UnitOfWork(engine) as uow:
        job = uow.session.query(Job).one()
        assert job.job_type == "database.full_policy_database"
        assert job.request_json == {"report_format": "xlsx"}

    assert InlineOutboxDrainer(engine, ReportJobExecutor(engine, store)).drain_job(
        str(created.snapshot.job_id)
    )
    with UnitOfWork(engine) as uow:
        job = uow.session.query(Job).one()
        artifact = uow.session.query(Artifact).one()
        assert job.status == "succeeded"
        assert artifact.filename == "insurance_database_full.xlsx"
        content = store.get(artifact.storage_key)
        assert content[:2] == b"PK"

    with UnitOfWork(engine) as uow:
        csv_job = ReportJobService(uow.session, actor=actor).create_full_policy_database_job(
            report_format="csv",
            idempotency_key="full-db-job-csv",
        )
        uow.commit()
    assert InlineOutboxDrainer(engine, ReportJobExecutor(engine, store)).drain_job(
        str(csv_job.snapshot.job_id)
    )
    with UnitOfWork(engine) as uow:
        csv_artifact = (
            uow.session.query(Artifact).filter_by(filename="insurance_database_full.zip").one()
        )
        zip_bytes = store.get(csv_artifact.storage_key)
        assert zip_bytes[:2] == b"PK"


def test_full_policy_database_job_cancel_and_retry(tmp_path):
    engine = init_db(str(tmp_path / "report-full-policy-db-cancel.db"))
    user_id = _seed(engine)
    actor = AuditActor(user_id=user_id, email="operator@example.com", role="user")
    with UnitOfWork(engine) as uow:
        created = ReportJobService(uow.session, actor=actor).create_full_policy_database_job(
            report_format="csv",
            idempotency_key="full-db-cancel-1",
        )
        snapshot = ReportJobService(uow.session, actor=actor).request_cancel(
            str(created.snapshot.job_id)
        )
        uow.commit()
    assert snapshot.status == JobStatus.CANCELLED

    with UnitOfWork(engine) as uow:
        retried = ReportJobService(uow.session, actor=actor).retry_failed_job(
            str(created.snapshot.job_id)
        )
        uow.commit()
    assert retried.created is True
    assert retried.snapshot.job_id != created.snapshot.job_id
    with UnitOfWork(engine) as uow:
        jobs = uow.session.query(Job).order_by(Job.id).all()
        assert len(jobs) == 2
        assert jobs[1].job_type == "database.full_policy_database"
        assert jobs[1].request_json == {"report_format": "csv"}


def test_full_policy_database_wrong_actor_isolation(tmp_path):
    engine = init_db(str(tmp_path / "report-full-policy-db-authz.db"))
    with UnitOfWork(engine) as uow:
        owner = AppUser(email="owner@example.com", role="user", status="approved")
        other = AppUser(email="other@example.com", role="user", status="approved")
        uow.session.add_all(
            [
                owner,
                other,
                Policy(
                    policy_number="FULL-AUTHZ",
                    insured_name="Insured",
                    carrier_name="Carrier",
                    expiration_date=business_time.today() + timedelta(days=5),
                ),
            ]
        )
        uow.commit()
        owner_actor = AuditActor(user_id=int(owner.id), email=owner.email, role=owner.role)
        other_actor = AuditActor(user_id=int(other.id), email=other.email, role=other.role)
    with UnitOfWork(engine) as uow:
        created = ReportJobService(uow.session, actor=owner_actor).create_full_policy_database_job(
            report_format="xlsx",
            idempotency_key="full-db-authz-1",
        )
        uow.commit()
        job_uuid = str(created.snapshot.job_id)
    with UnitOfWork(engine) as uow:
        assert ReportJobService(uow.session, actor=other_actor).detail(job_uuid) is None
        with pytest.raises(ResourceNotFoundError):
            ReportJobService(uow.session, actor=other_actor).request_cancel(job_uuid)
        with pytest.raises(ResourceNotFoundError):
            ReportJobService(uow.session, actor=other_actor).retry_failed_job(job_uuid)


def test_search_results_job_executes_and_preserves_term(tmp_path):
    engine = init_db(str(tmp_path / "report-search-results.db"))
    user_id = _seed(engine)
    actor = AuditActor(user_id=user_id, email="operator@example.com", role="user")
    store = InMemoryArtifactStore()

    with UnitOfWork(engine) as uow:
        with pytest.raises(ValueError, match="non-empty search term"):
            ReportJobService(uow.session, actor=actor).create_search_results_job(
                search_term="   ",
                report_format="csv",
                idempotency_key="search-blank",
            )
        created = ReportJobService(uow.session, actor=actor).create_search_results_job(
            search_term="JOB-1",
            report_format="xlsx",
            idempotency_key="search-job-1",
        )
        uow.commit()
    with UnitOfWork(engine) as uow:
        job = uow.session.query(Job).one()
        assert job.job_type == "database.search_results_all"
        assert job.request_json == {"search_term": "JOB-1", "report_format": "xlsx"}

    assert InlineOutboxDrainer(engine, ReportJobExecutor(engine, store)).drain_job(
        str(created.snapshot.job_id)
    )
    with UnitOfWork(engine) as uow:
        job = uow.session.query(Job).one()
        artifact = uow.session.query(Artifact).one()
        assert job.status == "succeeded"
        assert artifact.filename == "insurance_search_results.xlsx"
        assert store.get(artifact.storage_key)[:2] == b"PK"


def test_search_results_job_cancel_and_retry_preserves_term(tmp_path):
    engine = init_db(str(tmp_path / "report-search-results-cancel.db"))
    user_id = _seed(engine)
    actor = AuditActor(user_id=user_id, email="operator@example.com", role="user")
    with UnitOfWork(engine) as uow:
        created = ReportJobService(uow.session, actor=actor).create_search_results_job(
            search_term="JOB-1",
            report_format="csv",
            idempotency_key="search-cancel-1",
        )
        snapshot = ReportJobService(uow.session, actor=actor).request_cancel(
            str(created.snapshot.job_id)
        )
        uow.commit()
    assert snapshot.status == JobStatus.CANCELLED

    with UnitOfWork(engine) as uow:
        retried = ReportJobService(uow.session, actor=actor).retry_failed_job(
            str(created.snapshot.job_id)
        )
        uow.commit()
    assert retried.created is True
    with UnitOfWork(engine) as uow:
        jobs = uow.session.query(Job).order_by(Job.id).all()
        assert len(jobs) == 2
        assert jobs[1].job_type == "database.search_results_all"
        assert jobs[1].request_json == {"search_term": "JOB-1", "report_format": "csv"}


def test_search_results_wrong_actor_isolation(tmp_path):
    engine = init_db(str(tmp_path / "report-search-results-authz.db"))
    with UnitOfWork(engine) as uow:
        owner = AppUser(email="owner@example.com", role="user", status="approved")
        other = AppUser(email="other@example.com", role="user", status="approved")
        uow.session.add_all(
            [
                owner,
                other,
                Policy(
                    policy_number="SEARCH-AUTHZ",
                    insured_name="Insured",
                    carrier_name="Carrier",
                    expiration_date=business_time.today() + timedelta(days=5),
                ),
            ]
        )
        uow.commit()
        owner_actor = AuditActor(user_id=int(owner.id), email=owner.email, role=owner.role)
        other_actor = AuditActor(user_id=int(other.id), email=other.email, role=other.role)
    with UnitOfWork(engine) as uow:
        created = ReportJobService(uow.session, actor=owner_actor).create_search_results_job(
            search_term="SEARCH",
            report_format="xlsx",
            idempotency_key="search-authz-1",
        )
        uow.commit()
        job_uuid = str(created.snapshot.job_id)
    with UnitOfWork(engine) as uow:
        assert ReportJobService(uow.session, actor=other_actor).detail(job_uuid) is None
        with pytest.raises(ResourceNotFoundError):
            ReportJobService(uow.session, actor=other_actor).request_cancel(job_uuid)
        with pytest.raises(ResourceNotFoundError):
            ReportJobService(uow.session, actor=other_actor).retry_failed_job(job_uuid)
