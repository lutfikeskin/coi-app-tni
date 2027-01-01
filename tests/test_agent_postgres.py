"""PostgreSQL-only checks for the assistant schema and concurrent admission."""

from __future__ import annotations

import threading
import time

import pytest
from alembic.config import Config
from sqlalchemy import inspect, text

from alembic import command
from core.application.agent.settings import AgentSettings
from core.application.agent.store import AgentStore, TurnCommand
from core.application.errors import ConflictError
from core.database import AppUser, create_engine, get_session
from core.platform.unit_of_work import UnitOfWork
from tests.agent_support import context_for

pytestmark = pytest.mark.postgres

PREVIOUS_HEAD = "ab12cd34ef56"
AGENT_HEAD = "d5e6f7a8b9c0"
SETTINGS = AgentSettings(enabled=True, model="fake-model")


def _alembic(monkeypatch, url: str, target: str, *, down: bool = False) -> None:
    monkeypatch.setenv("DATABASE_URL", url)
    (command.downgrade if down else command.upgrade)(Config("alembic.ini"), target)


def test_previous_head_upgrades_downgrades_and_upgrades_again(
    postgres_database_factory, monkeypatch
):
    url = postgres_database_factory()
    _alembic(monkeypatch, url, PREVIOUS_HEAD)
    _alembic(monkeypatch, url, AGENT_HEAD)
    engine = create_engine(url)
    try:
        tables = set(inspect(engine).get_table_names())
        assert {
            "agent_sessions",
            "agent_runs",
            "agent_messages",
            "agent_tool_calls",
            "agent_actions",
            "agent_budgets",
            "agent_skills",
        } <= tables
        with engine.connect() as connection:
            assert connection.execute(text("SELECT tenant_id FROM agent_budgets")).scalar() == 1
    finally:
        engine.dispose()
    _alembic(monkeypatch, url, PREVIOUS_HEAD, down=True)
    engine = create_engine(url)
    try:
        assert "agent_runs" not in set(inspect(engine).get_table_names())
    finally:
        engine.dispose()
    _alembic(monkeypatch, url, AGENT_HEAD)


def test_concurrent_admissions_allow_exactly_one_running_turn(
    postgres_database_factory, monkeypatch
):
    url = postgres_database_factory()
    _alembic(monkeypatch, url, "head")
    engine = create_engine(url)
    try:
        session = get_session(engine)
        user = AppUser(email="admin@example.com", role="admin", status="approved")
        session.add(user)
        session.commit()
        context = context_for(user.id)
        session.close()
        with UnitOfWork(engine) as uow:
            created = AgentStore(uow.session, context, SETTINGS).create(
                model="fake-model", codec="c"
            )
            uow.commit()

        barrier = threading.Barrier(2)
        results: list[str] = []

        def admit(key: str) -> None:
            with UnitOfWork(engine) as uow:
                store = AgentStore(uow.session, context, SETTINGS)
                barrier.wait()
                try:
                    store.admit(
                        created["id"],
                        TurnCommand(message="hi", expected_version=1, idempotency_key=key),
                        codec="c",
                        manifest={},
                    )
                    uow.commit()
                    results.append("admitted")
                except ConflictError as exc:
                    results.append(exc.error_code)

        threads = [threading.Thread(target=admit, args=(key * 20,)) for key in "ab"]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        assert sorted(results) == ["admitted", "agent.stale_version"]
        with engine.connect() as connection:
            running = connection.execute(
                text("SELECT count(*) FROM agent_runs WHERE status = 'running'")
            ).scalar()
        assert running == 1
    finally:
        engine.dispose()


def test_partial_unique_index_blocks_two_running_runs_per_session(
    postgres_database_factory, monkeypatch
):
    url = postgres_database_factory()
    _alembic(monkeypatch, url, "head")
    engine = create_engine(url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO app_users (id, email, role, status) "
                    "VALUES (7, 'a@example.com', 'admin', 'approved')"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO agent_sessions (id, tenant_id, user_id, version, status, model, "
                    "codec, created_at, updated_at) VALUES ('s1', 1, 7, 1, 'active', 'm', 'c', "
                    "now(), now())"
                )
            )
        insert = text(
            "INSERT INTO agent_runs (id, tenant_id, user_id, session_id, turn_number, kind, "
            "idempotency_key, status, fence, lease_expires_at, cancel_requested, "
            "reserved_tokens, charged_tokens, model_requests, tool_calls, created_at) VALUES "
            "(:id, 1, 7, 's1', :turn, 'message', :id, 'running', 1, now(), false, 0, 0, 0, 0, "
            "now())"
        )
        with engine.begin() as connection:
            connection.execute(insert, {"id": "r1", "turn": 1})
        with pytest.raises(Exception, match="uq_agent_runs_active"):
            with engine.begin() as connection:
                connection.execute(insert, {"id": "r2", "turn": 2})
    finally:
        engine.dispose()


def _admin_context_and_session(engine):
    session = get_session(engine)
    user = AppUser(email="admin@example.com", role="admin", status="approved")
    session.add(user)
    session.commit()
    context = context_for(user.id)
    session.close()
    with UnitOfWork(engine) as uow:
        created = AgentStore(uow.session, context, SETTINGS).create(model="fake-model", codec="c")
        uow.commit()
    return context, created["id"]


def test_postgres_luna_rollover_preserves_legacy_turn_and_budget(
    postgres_database_factory, monkeypatch
):
    from core.agent_models import AgentRun
    from core.application.agent.contracts import AgentUsage
    from integrations.agent.pydantic_runtime import codec_for
    from tests.agent_responses import mark_anthropic_history

    url = postgres_database_factory()
    _alembic(monkeypatch, url, "head")
    engine = create_engine(url)
    luna = AgentSettings(enabled=True)
    try:
        context, old_id = _admin_context_and_session(engine)
        with UnitOfWork(engine) as uow:
            store = AgentStore(uow.session, context, SETTINGS)
            turn = store.admit(old_id, TurnCommand("old", 1, "a" * 20), codec="c", manifest={})
            store.finalize(
                turn.run_id,
                turn.fence,
                status="completed",
                error_code=None,
                usage=AgentUsage(120, 30, 1),
                text="Old answer",
            )
            mark_anthropic_history(uow.session, uow.session.get(AgentRun, turn.run_id))
            uow.commit()
        with UnitOfWork(engine) as uow:
            store = AgentStore(uow.session, context, luna)
            codec = codec_for(luna.provider)
            with pytest.raises(ConflictError) as refused:
                store.admit(old_id, TurnCommand("next", 2, "b" * 20), codec=codec, manifest={})
            assert refused.value.error_code == "agent.config_changed"
            old = uow.session.get(AgentRun, turn.run_id)
            assert (
                old.charged_tokens == 150 and old.native_history[1]["provider_name"] == "anthropic"
            )
            fresh = store.create(model=luna.model, codec=codec)
            turn = store.admit(
                fresh["id"], TurnCommand("new", 1, "c" * 20), codec=codec, manifest={}
            )
            assert turn.history == []
    finally:
        engine.dispose()


def test_admission_behind_a_held_budget_lock_answers_busy(postgres_database_factory, monkeypatch):
    """L8: a waiting admission gives up after the lock timeout instead of queueing."""

    url = postgres_database_factory()
    _alembic(monkeypatch, url, "head")
    engine = create_engine(url)
    try:
        context, session_id = _admin_context_and_session(engine)
        command = TurnCommand(message="hi", expected_version=1, idempotency_key="h" * 20)
        blocker = engine.connect()
        held = blocker.begin()
        blocker.execute(text("UPDATE agent_budgets SET version = version + 1 WHERE tenant_id = 1"))
        try:
            started = time.monotonic()
            with UnitOfWork(engine) as uow, pytest.raises(ConflictError) as caught:
                AgentStore(uow.session, context, SETTINGS).admit(
                    session_id, command, codec="c", manifest={}
                )
            waited = time.monotonic() - started
        finally:
            held.rollback()
            blocker.close()
        assert caught.value.error_code == "agent.busy"
        assert 1.5 <= waited < 10
        # Once the lock is free the same request is admitted.
        with UnitOfWork(engine) as uow:
            admission = AgentStore(uow.session, context, SETTINGS).admit(
                session_id, command, codec="c", manifest={}
            )
            uow.commit()
        assert admission.status == "running" and not admission.duplicate
    finally:
        engine.dispose()


def test_finalize_then_the_per_user_limit_on_postgres(postgres_database_factory, monkeypatch):
    """M8, M9 and L8 paths on PostgreSQL: lock order, uncapped charge, per-user sum."""

    from dataclasses import replace

    from core.agent_models import AgentBudget, AgentRun
    from core.application.agent.contracts import AgentUsage

    url = postgres_database_factory()
    _alembic(monkeypatch, url, "head")
    engine = create_engine(url)
    settings = replace(SETTINGS, user_daily_tokens=SETTINGS.reservation_tokens)
    try:
        context, session_id = _admin_context_and_session(engine)
        with UnitOfWork(engine) as uow:
            admission = AgentStore(uow.session, context, settings).admit(
                session_id,
                TurnCommand(message="hi", expected_version=1, idempotency_key="f" * 20),
                codec="c",
                manifest={},
            )
            uow.commit()
        spent = SETTINGS.reservation_tokens + 1_000  # more than was reserved
        with UnitOfWork(engine) as uow:
            AgentStore(uow.session, context, settings).finalize(
                admission.run_id,
                admission.fence,
                status="completed",
                error_code=None,
                usage=AgentUsage(input_tokens=spent, output_tokens=0, requests=8),
                text="done",
            )
            uow.commit()
        with UnitOfWork(engine) as uow:
            assert uow.session.get(AgentRun, admission.run_id).charged_tokens == spent
            assert uow.session.query(AgentBudget).filter_by(tenant_id=1).one().charged_tokens == (
                spent
            )
        with UnitOfWork(engine) as uow, pytest.raises(ConflictError) as caught:
            AgentStore(uow.session, context, settings).admit(
                session_id,
                TurnCommand(message="again", expected_version=2, idempotency_key="g" * 20),
                codec="c",
                manifest={},
            )
        assert caught.value.error_code == "agent.user_daily_limit"
    finally:
        engine.dispose()
