"""Shared helpers for durable-job contention scenarios across backends."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from threading import Barrier, Event
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine

from core.application.job_operations import JobLeaseLostError, JobOperationsService
from core.audit import AuditActor
from core.database import Artifact, AppUser, Base, Job, JobOutbox
from core.platform.unit_of_work import UnitOfWork


def sqlite_engine(tmp_path: Path, name: str) -> Engine:
    """Always build an isolated SQLite engine, even when DATABASE_URL is set."""

    engine = create_engine(f"sqlite:///{tmp_path / name}")
    Base.metadata.create_all(engine)
    return engine


def seed_actor(engine: Engine, *, email: str = "worker@example.com") -> AuditActor:
    with UnitOfWork(engine) as uow:
        user = AppUser(email=email, role="user", status="approved")
        uow.session.add(user)
        uow.commit()
        return AuditActor(user_id=int(user.id), email=email, role="user")


def create_job(
    engine: Engine,
    actor: AuditActor,
    *,
    idempotency_key: str,
    fingerprint: str = "fp-1",
    now=None,
):
    with UnitOfWork(engine) as uow:
        kwargs = {}
        if now is not None:
            kwargs["now"] = now
        job, created = JobOperationsService(uow.session, actor=actor, **kwargs).create_with_outbox(
            job_type="database.expiring_policies",
            request_json={"days": 30, "report_format": "csv"},
            request_fingerprint=fingerprint,
            idempotency_key=idempotency_key,
        )
        uow.commit()
        return job.job_uuid, created


def assert_two_workers_claim_one_job(engine: Engine, actor: AuditActor, *, key: str) -> None:
    job_uuid, _ = create_job(engine, actor, idempotency_key=key)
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


def assert_concurrent_same_actor_creation(engine: Engine, actor: AuditActor, *, key: str) -> None:
    barrier = Barrier(2)
    outcomes: list[tuple[str, bool]] = []

    def create():
        barrier.wait(timeout=5)
        with UnitOfWork(engine) as uow:
            job, created = JobOperationsService(uow.session, actor=actor).create_with_outbox(
                job_type="database.expiring_policies",
                request_json={"days": 30, "report_format": "csv"},
                request_fingerprint="same-fp",
                idempotency_key=key,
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
        assert (
            uow.session.query(Job)
            .filter(Job.idempotency_key == key)
            .count()
            == 1
        )
        assert uow.session.query(JobOutbox).join(Job).filter(Job.idempotency_key == key).count() == 1


def assert_expired_lease_reassignment(engine: Engine, actor: AuditActor, *, key: str) -> None:
    clock = {"now": datetime(2026, 7, 15, 12, 0, 0)}

    def now():
        return clock["now"]

    job_uuid, _ = create_job(engine, actor, idempotency_key=key, now=now)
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
                storage_key=f"stale-{key}",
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
            storage_key=f"fresh-{key}",
            filename="fresh.csv",
            content_type="text/csv",
            byte_count=3,
            sha256="b" * 64,
            expires_at=now() + timedelta(hours=1),
            result_summary={"policy_count": 1},
        )
        uow.commit()

    with UnitOfWork(engine) as uow:
        job = uow.session.query(Job).filter(Job.job_uuid == job_uuid).one()
        assert job.status == "succeeded"
        assert uow.session.query(Artifact).filter(Artifact.job_id == job.id).count() == 1


def assert_duplicate_completion_one_artifact(
    engine: Engine, actor: AuditActor, *, key: str
) -> None:
    job_uuid, _ = create_job(engine, actor, idempotency_key=key)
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
                    storage_key=f"{key}-{suffix}",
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
        job = uow.session.query(Job).filter(Job.job_uuid == job_uuid).one()
        assert job.status == "succeeded"
        assert uow.session.query(Artifact).filter(Artifact.job_id == job.id).count() == 1


def assert_two_publishers_claim_one_outbox(engine: Engine, actor: AuditActor, *, key: str) -> None:
    job_uuid, _ = create_job(engine, actor, idempotency_key=key)
    barrier = Barrier(2)
    results: list[object] = []

    def claim(owner: str):
        barrier.wait(timeout=5)
        with UnitOfWork(engine) as uow:
            claimed = JobOperationsService(uow.session, actor=actor).claim_outbox(
                job_uuid, lease_owner=owner
            )
            uow.commit()
            results.append(claimed)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(claim, "publisher-a"), pool.submit(claim, "publisher-b")]
        for future in futures:
            future.result(timeout=10)

    winners = [message for message in results if message is not None]
    assert len(winners) == 1
    assert sum(1 for message in results if message is None) == 1
    with UnitOfWork(engine) as uow:
        message = (
            uow.session.query(JobOutbox)
            .join(Job)
            .filter(Job.job_uuid == job_uuid)
            .one()
        )
        assert message.status == "dispatching"
        assert message.attempt_count == 1
