"""SQLite contention tests for durable job claim, outbox, and lease fencing."""

from __future__ import annotations

import pytest

from job_concurrency_support import (
    assert_concurrent_same_actor_creation,
    assert_duplicate_completion_one_artifact,
    assert_expired_lease_reassignment,
    assert_two_publishers_claim_one_outbox,
    assert_two_workers_claim_one_job,
    seed_actor,
    sqlite_engine,
)


pytestmark = pytest.mark.concurrency


def test_two_workers_claim_one_job_exactly_once(tmp_path):
    engine = sqlite_engine(tmp_path, "claim.db")
    actor = seed_actor(engine)
    assert_two_workers_claim_one_job(engine, actor, key="claim-once")


def test_concurrent_same_actor_creation_keeps_one_job_and_outbox(tmp_path):
    engine = sqlite_engine(tmp_path, "create.db")
    actor = seed_actor(engine)
    assert_concurrent_same_actor_creation(engine, actor, key="shared-key")


def test_expired_lease_can_be_reassigned_and_old_token_cannot_complete(tmp_path):
    engine = sqlite_engine(tmp_path, "lease.db")
    actor = seed_actor(engine)
    assert_expired_lease_reassignment(engine, actor, key="lease-reassign")


def test_duplicate_completion_produces_one_artifact(tmp_path):
    engine = sqlite_engine(tmp_path, "dup-complete.db")
    actor = seed_actor(engine)
    assert_duplicate_completion_one_artifact(engine, actor, key="dup-complete")


def test_two_publishers_claim_one_outbox_exactly_once(tmp_path):
    engine = sqlite_engine(tmp_path, "outbox.db")
    actor = seed_actor(engine)
    assert_two_publishers_claim_one_outbox(engine, actor, key="outbox-once")
