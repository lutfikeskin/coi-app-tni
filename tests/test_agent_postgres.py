"""PostgreSQL-only checks for the assistant schema and concurrent admission."""

from __future__ import annotations

import threading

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

PREVIOUS_HEAD = "u6v7w8x9y0z1"
AGENT_HEAD = "y0z1a2b3c4d5"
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
