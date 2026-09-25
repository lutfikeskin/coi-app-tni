"""Prepare → confirm COI generation through the assistant (fake model, real PDF)."""

import asyncio

import pytest
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from core.agent_models import AgentAction
from core.application.agent.settings import AgentSettings
from core.application.agent.store import TurnCommand
from core.application.artifact_storage import InMemoryArtifactStore
from core.application.errors import ConflictError
from core.database import CoiHolder, Job, get_session
from core.platform.runtime import AppRuntime
from integrations.agent.pydantic_runtime import PydanticAIRuntime
from tests.agent_support import add_user, context_for, make_engine, seed_policies

HOLDER = {
    "name": "HH EXPRESS INC",
    "address": "6741 Ringgold Rd, Ste C",
    "city": "Chattanooga",
    "state": "TN",
    "zip": "37412",
    "email": "",
}


def _holder(engine, **overrides):
    session = get_session(engine)
    try:
        record = {**HOLDER, **overrides}
        session.add(CoiHolder(tenant_id=1, name_key=record["name"].casefold(), **record))
        session.commit()
    finally:
        session.close()


def _stream_for(policy_id, holder="HH EXPRESS INC"):
    async def stream(messages, info):
        returned = [
            part
            for message in messages
            for part in message.parts
            if part.part_kind == "tool-return"
        ]
        if not returned:
            yield {0: DeltaToolCall(name="coi_holder_search", json_args='{"query": "HH Express"}')}
        elif len(returned) == 1:
            args = f'{{"policy_id": {policy_id}, "holder_name": "{holder}"}}'
            yield {0: DeltaToolCall(name="coi_prepare", json_args=args)}
        else:
            yield "Prepared. Press **Generate COI** to create the PDF."

    return stream


class World:
    def __init__(self, tmp_path, monkeypatch):
        monkeypatch.setenv("AGENT_ENABLED", "true")
        monkeypatch.setenv("AGENT_MODEL", "fake-model")
        self.engine = make_engine(tmp_path)
        self.ids = seed_policies(self.engine)
        self.user_id = add_user(self.engine)
        self.context = context_for(self.user_id)
        self.runtime = AppRuntime(engine=self.engine, artifact_store=InMemoryArtifactStore())
        assert self.runtime.agent_settings == AgentSettings(enabled=True, model="fake-model")

    def service(self, stream):
        self.runtime.agent_runtime_factory = lambda settings: PydanticAIRuntime(
            FunctionModel(stream_function=stream)
        )
        return self.runtime.agent_service(self.context, web_session_id=None)


async def _turn(service, session_id, text, key, version):
    command = TurnCommand(message=text, expected_version=version, idempotency_key=key)
    admission = await service.admit(session_id, command)
    return [event async for event in service.stream(admission, command)]


def _prepare(world):
    _holder(world.engine)
    service = world.service(_stream_for(world.ids["auto"]))
    session = asyncio.run(service.create_session())
    events = asyncio.run(_turn(service, session["id"], "COI for Rebber to HH Express", "k" * 20, 1))
    proposed = [event for event in events if event["type"] == "action.proposed"]
    return service, session, events, proposed


@pytest.fixture
def world(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


def test_prepare_stages_a_proposal_without_creating_a_job(world):
    _, _, events, proposed = _prepare(world)
    assert events[-1]["type"] == "run.completed"
    assert len(proposed) == 1
    summary = proposed[0]["action"]["summary"]
    assert summary["confirm_label"] == "Generate COI"
    labels = {field["label"]: field["value"] for field in summary["fields"]}
    assert labels["Policy"].startswith("9300217157")
    assert "Chattanooga" in labels["Holder"]
    session = get_session(world.engine)
    try:
        assert session.query(Job).count() == 0
        action = session.query(AgentAction).one()
        assert action.status == "pending" and len(action.fingerprint) == 64
    finally:
        session.close()


def test_confirm_generates_once_and_links_the_job(world):
    service, session, _, proposed = _prepare(world)
    action_id = proposed[0]["action"]["id"]
    result = asyncio.run(service.confirm_action(session["id"], action_id, "c" * 20))
    assert result["action_status"] == "executed"
    assert "is ready" in result["text"]
    assert any(source["href"].startswith("/coi/create/jobs/") for source in result["sources"])
    with pytest.raises(ConflictError) as again:
        asyncio.run(service.confirm_action(session["id"], action_id, "d" * 20))
    assert again.value.error_code == "agent.action_executed"
    duplicate = asyncio.run(service.confirm_action(session["id"], action_id, "c" * 20))
    assert duplicate["duplicate"] is True
    db = get_session(world.engine)
    try:
        jobs = db.query(Job).all()
        assert len(jobs) == 1 and jobs[0].status == "succeeded"
        assert jobs[0].actor_user_id == world.user_id
    finally:
        db.close()
    view = asyncio.run(service.load_session(session["id"]))
    assert view["runs"][-1]["kind"] == "action"
    assert view["runs"][0]["actions"][0]["status"] == "executed"


def test_changed_inputs_after_prepare_are_rejected(world):
    service, session, _, proposed = _prepare(world)
    db = get_session(world.engine)
    try:
        holder = db.query(CoiHolder).one()
        holder.address = "1 New Street"
        db.commit()
    finally:
        db.close()
    result = asyncio.run(
        service.confirm_action(session["id"], proposed[0]["action"]["id"], "e" * 20)
    )
    assert result["action_status"] == "failed"
    assert "changed" in result["text"]
    db = get_session(world.engine)
    try:
        assert db.query(Job).count() == 0
        assert db.query(AgentAction).one().error_code == "coi.preparation_changed"
    finally:
        db.close()


def test_incomplete_holder_cannot_be_prepared(world):
    _holder(world.engine, name="NO ADDRESS LLC", address="", city="", state="", zip="")
    service = world.service(_stream_for(world.ids["auto"], holder="NO ADDRESS LLC"))
    session = asyncio.run(service.create_session())
    events = asyncio.run(_turn(service, session["id"], "COI", "k" * 20, 1))
    assert not [event for event in events if event["type"] == "action.proposed"]
    failed = [e for e in events if e["type"] == "tool.completed" and e["status"] == "failed"]
    assert failed


def test_confirm_is_refused_after_access_is_revoked(world):
    from core.application.errors import ForbiddenError
    from core.database import AppUser

    service, session, _, proposed = _prepare(world)
    db = get_session(world.engine)
    try:
        db.get(AppUser, world.user_id).role = "operator"
        db.commit()
    finally:
        db.close()
    with pytest.raises(ForbiddenError):
        asyncio.run(service.confirm_action(session["id"], proposed[0]["action"]["id"], "f" * 20))
    db = get_session(world.engine)
    try:
        assert db.query(Job).count() == 0
        assert db.query(AgentAction).one().status == "pending"
    finally:
        db.close()


def test_holder_add_is_an_audited_write(world):
    from core.database import AuditEvent

    async def add(messages, info):
        if any(p.part_kind == "tool-return" for m in messages for p in m.parts):
            yield "Added."
            return
        yield {
            0: DeltaToolCall(
                name="coi_holder_add",
                json_args=(
                    '{"name": "Delta Express LLC", "address": "1 Main St", "city": "Dallas", '
                    '"state": "tx", "zip": "75201"}'
                ),
            )
        }

    service = world.service(add)
    session = asyncio.run(service.create_session())
    asyncio.run(_turn(service, session["id"], "Add Delta Express", "k" * 20, 1))
    db = get_session(world.engine)
    try:
        holder = db.query(CoiHolder).filter_by(name="Delta Express LLC").one()
        assert holder.state == "TX"
        assert db.query(AuditEvent).filter_by(action="coi.holder_added").count() == 1
    finally:
        db.close()
