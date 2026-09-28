"""Unit tests for durable job reconcile and artifact cleanup maintenance."""

from __future__ import annotations

from datetime import datetime, timedelta
from uuid import uuid4

from core.application.artifact_storage import InMemoryArtifactStore
from core.application.dto.operations import ArtifactStatus, JobStatus
from core.application.job_maintenance import JobMaintenanceService
from core.application.job_operations import JobOperationsService
from core.audit import AuditActor
from core.database import AppUser, Artifact, Job, JobOutbox, init_db
from core.platform.unit_of_work import UnitOfWork
from worker.celery_app import celery_app
from worker.tasks import cleanup_expired_artifacts, reconcile_durable_jobs


class RecordingDispatcher:
    def __init__(self, *, succeed: bool = True) -> None:
        self.calls: list[str] = []
        self.succeed = succeed

    def dispatch(self, job_uuid: str) -> bool:
        self.calls.append(job_uuid)
        return self.succeed


def _seed_actor(engine) -> AuditActor:
    with UnitOfWork(engine) as uow:
        user = AppUser(email="maintain@example.com", role="user", status="approved")
        uow.session.add(user)
        uow.commit()
        return AuditActor(user_id=int(user.id), email=user.email, role=user.role)


def test_publish_pending_outbox_dispatches_claimable_jobs(tmp_path):
    engine = init_db(str(tmp_path / "maintain-outbox.db"))
    actor = _seed_actor(engine)
    dispatcher = RecordingDispatcher()
    with UnitOfWork(engine) as uow:
        job, _ = JobOperationsService(uow.session, actor=actor).create_with_outbox(
            job_type="database.expiring_policies",
            request_json={"days": 30},
            request_fingerprint="fp-maintain-1",
            idempotency_key="maintain-1",
        )
        job_uuid = job.job_uuid
        uow.commit()

    counters = JobMaintenanceService(
        engine,
        InMemoryArtifactStore(),
        job_dispatcher=dispatcher,
    ).reconcile()

    assert counters.outbox_published == 1
    assert dispatcher.calls == [job_uuid]


def test_reset_dispatched_outbox_for_stale_queued_job(tmp_path):
    engine = init_db(str(tmp_path / "maintain-republish.db"))
    actor = _seed_actor(engine)
    now = datetime(2026, 7, 15, 12, 0, 0)
    with UnitOfWork(engine) as uow:
        job, _ = JobOperationsService(uow.session, actor=actor, now=lambda: now).create_with_outbox(
            job_type="database.expiring_policies",
            request_json={"days": 30},
            request_fingerprint="fp-maintain-2",
            idempotency_key="maintain-2",
        )
        message = uow.session.query(JobOutbox).one()
        message.status = "dispatched"
        message.dispatched_at = now - timedelta(seconds=600)
        uow.commit()
        job_uuid = job.job_uuid

    dispatcher = RecordingDispatcher()
    counters = JobMaintenanceService(
        engine,
        InMemoryArtifactStore(),
        job_dispatcher=dispatcher,
        now=lambda: now,
        republish_after_seconds=300,
    ).reconcile()

    assert counters.outbox_reset_for_republish == 1
    assert counters.outbox_published == 1
    assert dispatcher.calls == [job_uuid]
    with UnitOfWork(engine) as uow:
        # Dispatcher only recorded; outbox still pending until real claim.
        message = uow.session.query(JobOutbox).one()
        assert message.status == "pending"


def test_requeue_and_fail_exhausted_stale_leases(tmp_path):
    engine = init_db(str(tmp_path / "maintain-leases.db"))
    actor = _seed_actor(engine)
    now = datetime(2026, 7, 15, 12, 0, 0)
    with UnitOfWork(engine) as uow:
        ops = JobOperationsService(uow.session, actor=actor, now=lambda: now - timedelta(hours=1))
        retryable, _ = ops.create_with_outbox(
            job_type="database.expiring_policies",
            request_json={"days": 30},
            request_fingerprint="fp-retry",
            idempotency_key="lease-retry",
        )
        exhausted, _ = ops.create_with_outbox(
            job_type="database.expiring_policies",
            request_json={"days": 30},
            request_fingerprint="fp-fail",
            idempotency_key="lease-fail",
        )
        retryable.status = JobStatus.RUNNING.value
        retryable.attempt_count = 1
        retryable.max_attempts = 3
        retryable.lease_owner = "worker-a"
        retryable.lease_token = str(uuid4())
        retryable.lease_expires_at = now - timedelta(seconds=10)
        exhausted.status = JobStatus.RUNNING.value
        exhausted.attempt_count = 3
        exhausted.max_attempts = 3
        exhausted.lease_owner = "worker-b"
        exhausted.lease_token = str(uuid4())
        exhausted.lease_expires_at = now - timedelta(seconds=10)
        uow.commit()
        retry_uuid = retryable.job_uuid
        fail_uuid = exhausted.job_uuid

    counters = JobMaintenanceService(
        engine,
        InMemoryArtifactStore(),
        job_dispatcher=RecordingDispatcher(),
        now=lambda: now,
    ).reconcile()

    assert counters.jobs_requeued == 1
    assert counters.jobs_failed_exhausted == 1
    with UnitOfWork(engine) as uow:
        retry_job = uow.session.query(Job).filter(Job.job_uuid == retry_uuid).one()
        fail_job = uow.session.query(Job).filter(Job.job_uuid == fail_uuid).one()
        assert retry_job.status == JobStatus.QUEUED.value
        assert retry_job.lease_token is None
        assert fail_job.status == JobStatus.FAILED.value
        assert fail_job.error_code == "lease_exhausted"


def test_cleanup_expired_artifacts_deletes_store_bytes(tmp_path):
    engine = init_db(str(tmp_path / "maintain-artifacts.db"))
    actor = _seed_actor(engine)
    store = InMemoryArtifactStore()
    now = datetime(2026, 7, 15, 12, 0, 0)
    key = "reports/expired-1.csv"
    store.put(key, b"policy,expiry\n", content_type="text/csv")
    with UnitOfWork(engine) as uow:
        job, _ = JobOperationsService(uow.session, actor=actor, now=lambda: now).create_with_outbox(
            job_type="database.expiring_policies",
            request_json={"days": 30},
            request_fingerprint="fp-art",
            idempotency_key="artifact-1",
        )
        job.status = JobStatus.SUCCEEDED.value
        uow.session.add(
            Artifact(
                artifact_uuid=str(uuid4()),
                job_id=job.id,
                result_slot="result",
                kind="database_report",
                purpose="download",
                status=ArtifactStatus.READY.value,
                storage_backend="memory",
                storage_key=key,
                filename="report.csv",
                content_type="text/csv",
                byte_count=14,
                sha256="a" * 64,
                created_at=now - timedelta(hours=2),
                ready_at=now - timedelta(hours=2),
                expires_at=now - timedelta(minutes=1),
            )
        )
        uow.commit()

    counters = JobMaintenanceService(
        engine,
        store,
        job_dispatcher=RecordingDispatcher(),
        now=lambda: now,
    ).cleanup_expired_artifacts()

    assert counters.artifacts_expired == 1
    assert counters.artifacts_deleted == 1
    assert counters.artifact_errors == 0
    with UnitOfWork(engine) as uow:
        artifact = uow.session.query(Artifact).one()
        assert artifact.status == ArtifactStatus.DELETED.value
        assert artifact.deleted_at is not None
    try:
        store.get(key)
        assert False, "expected artifact bytes to be deleted"
    except Exception as exc:
        assert "not found" in str(exc).lower()


def test_cleanup_tolerates_missing_store_object(tmp_path):
    engine = init_db(str(tmp_path / "maintain-orphan.db"))
    actor = _seed_actor(engine)
    store = InMemoryArtifactStore()
    now = datetime(2026, 7, 15, 12, 0, 0)
    key = "reports/missing.csv"
    with UnitOfWork(engine) as uow:
        job, _ = JobOperationsService(uow.session, actor=actor, now=lambda: now).create_with_outbox(
            job_type="database.expiring_policies",
            request_json={"days": 30},
            request_fingerprint="fp-orphan",
            idempotency_key="artifact-orphan",
        )
        job.status = JobStatus.SUCCEEDED.value
        uow.session.add(
            Artifact(
                artifact_uuid=str(uuid4()),
                job_id=job.id,
                result_slot="result",
                kind="database_report",
                purpose="download",
                status=ArtifactStatus.READY.value,
                storage_backend="memory",
                storage_key=key,
                filename="missing.csv",
                content_type="text/csv",
                byte_count=0,
                sha256="b" * 64,
                created_at=now - timedelta(hours=1),
                ready_at=now - timedelta(hours=1),
                expires_at=now - timedelta(seconds=1),
            )
        )
        uow.commit()

    counters = JobMaintenanceService(
        engine,
        store,
        job_dispatcher=RecordingDispatcher(),
        now=lambda: now,
    ).cleanup_expired_artifacts()

    assert counters.artifacts_deleted == 1
    assert counters.artifact_errors == 0
    with UnitOfWork(engine) as uow:
        assert uow.session.query(Artifact).one().status == ArtifactStatus.DELETED.value


def test_cleanup_records_store_delete_failure(tmp_path):
    engine = init_db(str(tmp_path / "maintain-store-fail.db"))
    actor = _seed_actor(engine)
    store = InMemoryArtifactStore()
    now = datetime(2026, 7, 15, 12, 0, 0)
    key = "reports/fail.csv"
    store.put(key, b"x", content_type="text/csv")
    store.inject_failure("delete", count=1)
    with UnitOfWork(engine) as uow:
        job, _ = JobOperationsService(uow.session, actor=actor, now=lambda: now).create_with_outbox(
            job_type="database.expiring_policies",
            request_json={"days": 30},
            request_fingerprint="fp-fail-del",
            idempotency_key="artifact-fail-del",
        )
        job.status = JobStatus.SUCCEEDED.value
        uow.session.add(
            Artifact(
                artifact_uuid=str(uuid4()),
                job_id=job.id,
                result_slot="result",
                kind="database_report",
                purpose="download",
                status=ArtifactStatus.READY.value,
                storage_backend="memory",
                storage_key=key,
                filename="fail.csv",
                content_type="text/csv",
                byte_count=1,
                sha256="c" * 64,
                created_at=now - timedelta(hours=1),
                ready_at=now - timedelta(hours=1),
                expires_at=now - timedelta(seconds=1),
            )
        )
        uow.commit()

    counters = JobMaintenanceService(
        engine,
        store,
        job_dispatcher=RecordingDispatcher(),
        now=lambda: now,
    ).cleanup_expired_artifacts()

    assert counters.artifact_errors == 1
    assert counters.artifacts_deleted == 0
    with UnitOfWork(engine) as uow:
        artifact = uow.session.query(Artifact).one()
        assert artifact.status == ArtifactStatus.EXPIRED.value
        assert artifact.delete_error_code == "store_delete_failed"


def test_celery_maintenance_tasks_run_eagerly(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "maintain-celery.db"))
    store = InMemoryArtifactStore()
    dispatcher = RecordingDispatcher()
    from core.platform.runtime import AppRuntime

    runtime = AppRuntime(engine=engine, artifact_store=store, job_dispatcher=dispatcher)
    monkeypatch.setattr("core.platform.runtime.AppRuntime", lambda: runtime)
    celery_app.conf.task_always_eager = True

    assert reconcile_durable_jobs()["outbox_published"] == 0
    assert cleanup_expired_artifacts()["artifacts_deleted"] == 0
    assert "reconcile-durable-jobs" in celery_app.conf.beat_schedule
    assert celery_app.conf.beat_schedule["reconcile-durable-jobs"]["schedule"] == 120.0
    assert celery_app.conf.worker_max_tasks_per_child == 100
    assert "cleanup-expired-artifacts" in celery_app.conf.beat_schedule


def test_cleanup_task_clears_expired_gmail_draft_pdfs(tmp_path, monkeypatch):
    from core.coi_draft_operations import COIDraftOperationService
    from core.database import COIEmailOperation
    from core.platform.runtime import AppRuntime

    engine = init_db(str(tmp_path / "maintain-drafts.db"))
    with UnitOfWork(engine) as uow:
        service = COIDraftOperationService(uow.session)
        values = {
            "sender_email": "agent@example.com",
            "recipient_text": "holder@example.com",
            "subject": "COI",
            "body_text": "Attached",
            "attachment_bytes": b"%PDF-1.4 test",
            "attachment_filename": "coi.pdf",
        }
        expired = service.enqueue(holder_name="Expired", **values)
        current = service.enqueue(holder_name="Current", **values)
        expired.attachment_expires_at = datetime.utcnow() - timedelta(days=1)
        expired_uuid, current_uuid = expired.operation_uuid, current.operation_uuid
        uow.session.commit()

    runtime = AppRuntime(engine=engine, artifact_store=InMemoryArtifactStore())
    monkeypatch.setattr("core.platform.runtime.AppRuntime", lambda: runtime)
    celery_app.conf.task_always_eager = True

    payload = cleanup_expired_artifacts()

    assert payload["coi_draft_pdfs_cleared"] == 1
    assert payload["coi_draft_purge_errors"] == 0
    with UnitOfWork(engine) as uow:
        rows = {
            row.operation_uuid: row.attachment_pdf
            for row in uow.session.query(COIEmailOperation).all()
        }
    assert rows[expired_uuid] is None
    assert rows[current_uuid] == b"%PDF-1.4 test"


def test_renew_lease_extends_expiry_and_is_fenced_by_lease_token(tmp_path):
    import pytest

    from core.application.job_operations import DEFAULT_JOB_LEASE_SECONDS, JobLeaseLostError

    engine = init_db(str(tmp_path / "maintain-renew.db"))
    actor = _seed_actor(engine)
    clock = {"now": datetime(2026, 7, 15, 12, 0, 0)}
    with UnitOfWork(engine) as uow:
        ops = JobOperationsService(uow.session, actor=actor, now=lambda: clock["now"])
        job, _ = ops.create_with_outbox(
            job_type="database.expiring_policies",
            request_json={"days": 30},
            request_fingerprint="fp-renew",
            idempotency_key="lease-renew",
        )
        uow.commit()
        job_uuid = job.job_uuid

    with UnitOfWork(engine) as uow:
        ops = JobOperationsService(uow.session, actor=actor, now=lambda: clock["now"])
        claim = ops.claim(job_uuid, lease_owner="worker-a", lease_seconds=30)
        uow.commit()
    assert claim is not None
    assert claim.lease_expires_at == clock["now"] + timedelta(seconds=30)

    # Renewing inside the lease pushes expiry forward from "now" and heartbeats.
    clock["now"] += timedelta(seconds=20)
    with UnitOfWork(engine) as uow:
        ops = JobOperationsService(uow.session, actor=actor, now=lambda: clock["now"])
        renewed = ops.renew_lease(claim)
        uow.commit()
    assert renewed.lease_token == claim.lease_token
    assert renewed.lease_expires_at == clock["now"] + timedelta(seconds=DEFAULT_JOB_LEASE_SECONDS)
    with UnitOfWork(engine) as uow:
        row = uow.session.query(Job).filter(Job.job_uuid == job_uuid).one()
        assert row.lease_expires_at == renewed.lease_expires_at
        assert row.heartbeat_at == clock["now"]
        assert row.status == JobStatus.RUNNING.value

    # Maintenance leaves the renewed job alone: it is not stale.
    clock["now"] += timedelta(seconds=60)
    counters = JobMaintenanceService(
        engine,
        InMemoryArtifactStore(),
        job_dispatcher=RecordingDispatcher(),
        now=lambda: clock["now"],
    ).reconcile()
    assert counters.jobs_requeued == 0

    # Once the lease truly lapses and another worker claims, the old token
    # can no longer renew.
    clock["now"] += timedelta(seconds=DEFAULT_JOB_LEASE_SECONDS)
    with UnitOfWork(engine) as uow:
        ops = JobOperationsService(uow.session, actor=actor, now=lambda: clock["now"])
        second = ops.claim(job_uuid, lease_owner="worker-b")
        uow.commit()
    assert second is not None
    with UnitOfWork(engine) as uow:
        ops = JobOperationsService(uow.session, actor=actor, now=lambda: clock["now"])
        with pytest.raises(JobLeaseLostError):
            ops.renew_lease(claim)


def test_cleanup_task_purges_expired_extraction_cache_files(tmp_path, monkeypatch):
    import os
    import time

    from core.platform.runtime import AppRuntime
    from modules.extraction.extraction_local_cache import ExtractionCache

    cache_dir = tmp_path / "extraction-cache"
    monkeypatch.setenv("EXTRACTION_CACHE_DIR", str(cache_dir))
    cache = ExtractionCache()
    cache.save("e" * 64, {"ok": True})
    cache.save("f" * 64, {"ok": True})
    stale = cache_dir / f"{cache._result_storage_key('f' * 64, 'auto')}.json"
    old = time.time() - 48 * 3600
    os.utime(stale, (old, old))

    engine = init_db(str(tmp_path / "maintain-cache.db"))
    runtime = AppRuntime(engine=engine, artifact_store=InMemoryArtifactStore())
    monkeypatch.setattr("core.platform.runtime.AppRuntime", lambda: runtime)
    celery_app.conf.task_always_eager = True

    payload = cleanup_expired_artifacts()

    assert payload["extraction_cache_files_purged"] == 1
    assert payload["extraction_cache_purge_errors"] == 0
    assert not stale.exists()
    assert cache.get("e" * 64) == {"ok": True}


def test_cleanup_task_settles_stale_budget_reservations(tmp_path, monkeypatch):
    from core.application.usage_service import UsageService
    from core.database import ApiUsage
    from core.platform.runtime import AppRuntime

    engine = init_db(str(tmp_path / "maintain-reservations.db"))
    with UnitOfWork(engine) as uow:
        service = UsageService(uow.session)
        stale = service.reserve_usage(
            model_name="m",
            request_type="extract",
            correlation_id="old",
            daily_limit=10.0,
            reserved_cost=0.05,
        )
        live = service.reserve_usage(
            model_name="m",
            request_type="extract",
            correlation_id="new",
            daily_limit=10.0,
            reserved_cost=0.05,
        )
        stale.timestamp = datetime.utcnow() - timedelta(hours=2)
        stale_id, live_id = stale.id, live.id
        uow.commit()

    runtime = AppRuntime(engine=engine, artifact_store=InMemoryArtifactStore())
    monkeypatch.setattr("core.platform.runtime.AppRuntime", lambda: runtime)
    celery_app.conf.task_always_eager = True

    payload = cleanup_expired_artifacts()

    assert payload["usage_reservations_expired"] == 1
    assert payload["usage_reservation_errors"] == 0
    with UnitOfWork(engine) as uow:
        rows = {row.id: (row.status, row.cost) for row in uow.session.query(ApiUsage).all()}
        assert rows[stale_id] == ("interrupted", 0.0)
        assert rows[live_id] == ("reserved", 0.05)
        assert UsageService(uow.session).get_daily_usage() == 0.05


def test_cleanup_task_purges_expired_sign_in_attempts(tmp_path, monkeypatch):
    from core.application.web_auth_attempts import WebAuthAttemptService
    from core.database import WebAuthAttempt
    from core.platform.runtime import AppRuntime

    engine = init_db(str(tmp_path / "maintain-auth-attempts.db"))
    now = datetime.utcnow()
    with UnitOfWork(engine) as uow:
        service = WebAuthAttemptService(uow.session)
        service.create(return_to="/", now=now - timedelta(hours=3))  # abandoned, old
        consumed = service.create(return_to="/", now=now - timedelta(hours=3))
        service.consume(
            state=consumed.state,
            browser_binding=consumed.browser_binding,
            now=now - timedelta(hours=3),
        )
        service.create(return_to="/", now=now)  # live
        uow.commit()

    runtime = AppRuntime(engine=engine, artifact_store=InMemoryArtifactStore())
    monkeypatch.setattr("core.platform.runtime.AppRuntime", lambda: runtime)
    celery_app.conf.task_always_eager = True

    payload = cleanup_expired_artifacts()

    assert payload["auth_attempts_deleted"] == 2
    assert payload["auth_attempt_purge_errors"] == 0
    with UnitOfWork(engine) as uow:
        assert uow.session.query(WebAuthAttempt).count() == 1


def test_cleanup_task_applies_assistant_retention(tmp_path, monkeypatch):
    from core.agent_models import AgentMessage, AgentRun, AgentSession
    from core.database import AppUser
    from core.platform.runtime import AppRuntime

    engine = init_db(str(tmp_path / "maintain-agent.db"))
    old = datetime.utcnow() - timedelta(days=400)
    with UnitOfWork(engine) as uow:
        user = AppUser(email="admin@example.com", role="admin", status="approved")
        uow.session.add(user)
        uow.session.flush()
        chat = AgentSession(
            tenant_id=1,
            user_id=user.id,
            version=2,
            status="active",
            model="m",
            codec="c",
            created_at=old,
            updated_at=old,
        )
        uow.session.add(chat)
        uow.session.flush()
        run = AgentRun(
            tenant_id=1,
            user_id=user.id,
            session_id=chat.id,
            turn_number=1,
            kind="message",
            idempotency_key="k",
            status="completed",
            fence=1,
            lease_expires_at=old,
            cancel_requested=False,
            reserved_tokens=0,
            charged_tokens=0,
            model_requests=1,
            tool_calls=0,
            created_at=old,
        )
        uow.session.add(run)
        uow.session.flush()
        uow.session.add(
            AgentMessage(
                tenant_id=1,
                session_id=chat.id,
                run_id=run.id,
                sequence=1,
                role="user",
                content="policy 123",
            )
        )
        uow.commit()

    runtime = AppRuntime(engine=engine, artifact_store=InMemoryArtifactStore())
    monkeypatch.setattr("core.platform.runtime.AppRuntime", lambda: runtime)
    celery_app.conf.task_always_eager = True

    payload = cleanup_expired_artifacts()

    assert payload["agent_purge_errors"] == 0
    assert payload["agent_runs_deleted"] == 1
    with UnitOfWork(engine) as uow:
        assert uow.session.query(AgentMessage).count() == 0
        assert uow.session.query(AgentSession).count() == 0
