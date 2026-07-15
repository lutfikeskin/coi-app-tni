"""Contention tests for durable job claim, outbox, and lease fencing.

These tests use SQLite + threads to validate state-machine behavior under
contention. They do not prove PostgreSQL row-locking semantics; mark them with
``concurrency`` so they can be selected independently when a Postgres profile
is available.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Barrier, Event
from uuid import uuid4

import pytest

from core.application.job_operations import JobLeaseLostError, JobOperationsService
from core.audit import AuditActor
from core.database import Artifact, AppUser, Job, JobOutbox, init_db
from core.platform.unit_of_work import UnitOfWork


pytestmark = pytest.mark.concurrency


def _seed_actor(engine) -> AuditActor:
    with UnitOfWork(engine) as uow:
        user = AppUser(email="worker@example.com", role="user", status="approved")
        uow.session.add(user)
        uow.commit()
        return AuditActor(user_id=int(user.id), email="worker@example.com", role="user")


def _create_job(engine, actor: AuditActor, *, idempotency_key: str, fingerprint: str = "fp-1"):
    with UnitOfWork(engine) as uow:
        job, created = JobOperationsService(uow.session, actor=actor).create_with_outbox(
            job_type="database.expiring_policies",
            request_json={"days": 30, "report_format": "csv"},
            request_fingerprint=fingerprint,
            idempotency_key=idempotency_key,
        )
        uow.commit()
        return job.job_uuid, created


def test_two_workers_claim_one_job_exactly_once(tmp_path):
    engine = init_db(str(tmp_path / "claim.db"))
    actor = _seed_actor(engine)
    job_uuid, _ = _create_job(engine, actor, idempotency_key="claim-once")
    barrier = Barrier(2)
    results: list[object] = []

    def claim(owner: str):
        barrier.wait(timeout=5)
        with UnitOfWork(engine) as uow:
            claimed = JobOperationsService(uow.session, actor=actor).claim(
                job_uuid, lease_owner=owner
            )
            uow.commit()
            results.append(claimed)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(claim, "worker-a"), pool.submit(claim, "worker-b")]
        for future in futures:
            future.result(timeout=10)

    winners = [claim for claim in results if claim is not None]
    assert len(winners) == 1
    assert sum(1 for claim in results if claim is None) == 1


def test_concurrent_same_actor_creation_keeps_one_job_and_outbox(tmp_path):
    engine = init_db(str(tmp_path / "create.db"))
    actor = _seed_actor(engine)
    barrier = Barrier(2)
    outcomes: list[tuple[str, bool]] = []

    def create():
        barrier.wait(timeout=5)
        with UnitOfWork(engine) as uow:
            job, created = JobOperationsService(uow.session, actor=actor).create_with_outbox(
                job_type="database.expiring_policies",
                request_json={"days": 30, "report_format": "csv"},
                request_fingerprint="same-fp",
                idempotency_key="shared-key",
            )
            uow.commit()
            outcomes.append((job.job_uuid, created))

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(create), pool.submit(create)]
        for future in futures:
            future.result(timeout=10)

    assert len({job_uuid for job_uuid, _ in outcomes}) == 1
    assert sorted(created for _, created in outcomes) == [False, True]
    with UnitOfWork(engine) as uow:
        assert uow.session.query(Job).count() == 1
        assert uow.session.query(JobOutbox).count() == 1


def test_expired_lease_can_be_reassigned_and_old_token_cannot_complete(tmp_path):
    engine = init_db(str(tmp_path / "lease.db"))
    actor = _seed_actor(engine)
    clock = {"now": datetime(2026, 7, 15, 12, 0, 0)}

    def now():
        return clock["now"]

    job_uuid, _ = _create_job(engine, actor, idempotency_key="lease-reassign")
    with UnitOfWork(engine) as uow:
        first = JobOperationsService(uow.session, actor=actor, now=now).claim(
            job_uuid, lease_owner="worker-old", lease_seconds=30
        )
        uow.commit()
    assert first is not None

    clock["now"] = clock["now"] + timedelta(seconds=31)
    with UnitOfWork(engine) as uow:
        second = JobOperationsService(uow.session, actor=actor, now=now).claim(
            job_uuid, lease_owner="worker-new", lease_seconds=30
        )
        uow.commit()
    assert second is not None
    assert second.lease_owner == "worker-new"
    assert second.attempt_count == 2

    with UnitOfWork(engine) as uow:
        with pytest.raises(JobLeaseLostError):
            JobOperationsService(uow.session, actor=actor, now=now).complete_with_artifact(
                first,
                artifact_uuid=str(uuid4()),
                storage_backend="memory",
                storage_key="stale-key",
                filename="stale.csv",
                content_type="text/csv",
                byte_count=1,
                sha256="a" * 64,
                expires_at=now() + timedelta(hours=1),
                result_summary={"policy_count": 1},
            )
        uow.rollback()

    with UnitOfWork(engine) as uow:
        JobOperationsService(uow.session, actor=actor, now=now).complete_with_artifact(
            second,
            artifact_uuid=str(uuid4()),
            storage_backend="memory",
            storage_key="fresh-key",
            filename="fresh.csv",
            content_type="text/csv",
            byte_count=3,
            sha256="b" * 64,
            expires_at=now() + timedelta(hours=1),
            result_summary={"policy_count": 1},
        )
        uow.commit()

    with UnitOfWork(engine) as uow:
        job = uow.session.query(Job).one()
        assert job.status == "succeeded"
        assert uow.session.query(Artifact).count() == 1


def test_duplicate_completion_produces_one_artifact(tmp_path):
    engine = init_db(str(tmp_path / "dup-complete.db"))
    actor = _seed_actor(engine)
    job_uuid, _ = _create_job(engine, actor, idempotency_key="dup-complete")
    with UnitOfWork(engine) as uow:
        claim = JobOperationsService(uow.session, actor=actor).claim(
            job_uuid, lease_owner="worker-1"
        )
        uow.commit()
    assert claim is not None

    started = Event()
    release = Event()
    results: list[str] = []

    def complete(suffix: str):
        started.set()
        release.wait(timeout=5)
        try:
            with UnitOfWork(engine) as uow:
                JobOperationsService(uow.session, actor=actor).complete_with_artifact(
                    claim,
                    artifact_uuid=str(uuid4()),
                    storage_backend="memory",
                    storage_key=f"key-{suffix}",
                    filename=f"{suffix}.csv",
                    content_type="text/csv",
                    byte_count=4,
                    sha256="c" * 64,
                    expires_at=datetime.utcnow() + timedelta(hours=1),
                    result_summary={"policy_count": 1},
                )
                uow.commit()
            results.append("ok")
        except JobLeaseLostError:
            results.append("lost")

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(complete, "a"), pool.submit(complete, "b")]
        assert started.wait(timeout=5)
        release.set()
        for future in futures:
            future.result(timeout=10)

    assert sorted(results) == ["lost", "ok"]
    with UnitOfWork(engine) as uow:
        assert uow.session.query(Job).one().status == "succeeded"
        assert uow.session.query(Artifact).count() == 1
