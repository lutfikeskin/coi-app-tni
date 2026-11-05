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
