"""Assistant data in the worker's cleanup task, and the times its tools return."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from core.application.artifact_storage import InMemoryArtifactStore
from core.database import init_db
from core.platform.unit_of_work import UnitOfWork
from worker.celery_app import celery_app
from worker.tasks import cleanup_expired_artifacts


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


def test_assistant_tool_results_carry_eastern_times():
    from core.application.agent.executor import _json_default

    assert _json_default(datetime(2026, 9, 29, 8, 15)) == "2026-09-29T04:15:00-04:00"
    assert _json_default(date(2026, 9, 29)) == "2026-09-29"


def test_retention_failures_log_exception_type_without_text(tmp_path, monkeypatch, caplog):
    """A1-09: plugin retention catch blocks use log_failure and never log exception text."""

    from core.application.agent import plugin, store
    from core.application.bitrix_bot import inbox
    from core.platform.runtime import AppRuntime

    engine = init_db(str(tmp_path / "retention-log.db"))
    runtime = AppRuntime(engine=engine, artifact_store=InMemoryArtifactStore())

    def explode_inbox(_session):
        raise RuntimeError("WHERE vin = '1FUJHHDR0LLLH1234' AND name = 'Rebber United'")

    def explode_assistant(_session, _settings):
        raise RuntimeError("WHERE policy_number = '9300217157' AND email = 'ops@example.com'")

    monkeypatch.setattr(inbox, "purge", explode_inbox)
    monkeypatch.setattr(store, "purge_agent_data", explode_assistant)
    with caplog.at_level("ERROR", logger="worker.tasks"):
        result = plugin.retention(runtime)
    assert result == {"agent_purge_errors": 1, "bitrix_inbox_purge_errors": 1}
    assert "jobs.cleanup_artifacts Bitrix inbox retention failed: RuntimeError" in caplog.text
    assert "jobs.cleanup_artifacts assistant retention failed: RuntimeError" in caplog.text
    assert "explode_inbox" in caplog.text and "explode_assistant" in caplog.text
    for secret in ("1FUJHHDR0LLLH1234", "Rebber United", "9300217157", "ops@example.com"):
        assert secret not in caplog.text
