"""PostgreSQL contention tests for durable jobs (opt-in via DATABASE_URL)."""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import create_engine

from core.database import AppUser, Artifact, Base, Job, JobOutbox
from core.db_config import engine_kwargs, is_postgres_url, resolve_database_url
from core.platform.unit_of_work import UnitOfWork
from job_concurrency_support import (
    assert_concurrent_same_actor_creation,
    assert_duplicate_completion_one_artifact,
    assert_expired_lease_reassignment,
    assert_two_publishers_claim_one_outbox,
    assert_two_workers_claim_one_job,
    seed_actor,
)


pytestmark = [pytest.mark.postgres, pytest.mark.concurrency]


@pytest.fixture
def postgres_engine():
    url = resolve_database_url()
    if not is_postgres_url(url):
        pytest.skip("DATABASE_URL not set to PostgreSQL")
    engine = create_engine(url, **engine_kwargs(url))
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def postgres_actor(postgres_engine):
    email = f"job-concurrency-{uuid4().hex}@example.com"
    actor = seed_actor(postgres_engine, email=email)
    yield actor
    with UnitOfWork(postgres_engine) as uow:
        jobs = (
            uow.session.query(Job)
            .filter(Job.actor_user_id == actor.user_id)
            .all()
        )
        job_ids = [job.id for job in jobs]
        if job_ids:
            uow.session.query(Artifact).filter(Artifact.job_id.in_(job_ids)).delete(
                synchronize_session=False
            )
            uow.session.query(JobOutbox).filter(JobOutbox.job_id.in_(job_ids)).delete(
                synchronize_session=False
            )
            uow.session.query(Job).filter(Job.id.in_(job_ids)).delete(synchronize_session=False)
        uow.session.query(AppUser).filter(AppUser.id == actor.user_id).delete(
            synchronize_session=False
        )
        uow.commit()


def test_postgres_two_workers_claim_one_job_exactly_once(postgres_engine, postgres_actor):
    assert_two_workers_claim_one_job(
        postgres_engine, postgres_actor, key=f"pg-claim-{uuid4().hex}"
    )


def test_postgres_concurrent_same_actor_creation(postgres_engine, postgres_actor):
    assert_concurrent_same_actor_creation(
        postgres_engine, postgres_actor, key=f"pg-create-{uuid4().hex}"
    )


def test_postgres_expired_lease_reassignment(postgres_engine, postgres_actor):
    assert_expired_lease_reassignment(
        postgres_engine, postgres_actor, key=f"pg-lease-{uuid4().hex}"
    )


def test_postgres_duplicate_completion_one_artifact(postgres_engine, postgres_actor):
    assert_duplicate_completion_one_artifact(
        postgres_engine, postgres_actor, key=f"pg-dup-{uuid4().hex}"
    )


def test_postgres_two_publishers_claim_one_outbox(postgres_engine, postgres_actor):
    assert_two_publishers_claim_one_outbox(
        postgres_engine, postgres_actor, key=f"pg-outbox-{uuid4().hex}"
    )
