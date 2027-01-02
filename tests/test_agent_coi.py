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
        assert self.runtime.agent.settings == AgentSettings(enabled=True, model="fake-model")

    def service(self, stream):
        self.runtime.agent.runtime_factory = lambda settings: PydanticAIRuntime(
            FunctionModel(stream_function=stream)
        )
        return self.runtime.agent.service(self.context, web_session_id=None)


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
    # Coverages are the policy-derived defaults Create COI starts with.
    assert "Auto Liability" in labels["Coverages"]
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
    sources = {source["label"]: source for source in result["sources"]}
    assert sources["View COI PDF"]["href"].endswith("/preview")
    assert sources["View COI PDF"]["new_tab"] is True
    assert sources["Download COI"]["href"].endswith("/artifact")
    assert sources["Download COI"]["new_tab"] is False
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
        # The certificate carries the same coverage lines as the Create COI page.
        from core.application.coi_query import CoiQueryService
        from core.database import Policy

        expected = CoiQueryService(db, actor=world.context.actor).default_coverage_input(
            db.get(Policy, world.ids["auto"])
        )
        request = jobs[0].request_json
        assert request["has_auto_liability"] is expected.has_auto_liability is True
        assert request["has_general_liability"] is expected.has_general_liability
        assert request["has_cargo"] is expected.has_cargo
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


def _holder_add_stream(arguments):
    async def add(messages, info):
        if any(p.part_kind in {"tool-return", "retry-prompt"} for m in messages for p in m.parts):
            yield "Done."
            return
        yield {0: DeltaToolCall(name="coi_holder_add", json_args=arguments)}

    return add


def test_holder_is_saved_only_after_confirmation_and_without_email(world):
    from core.database import AuditEvent

    service = world.service(
        _holder_add_stream(
            '{"name": "Delta Express LLC", "address": "1 Main St", "city": "Dallas", '
            '"state": "tx", "zip": "75201"}'
        )
    )
    session = asyncio.run(service.create_session())
    events = asyncio.run(_turn(service, session["id"], "Add Delta Express", "k" * 20, 1))
    proposed = [event for event in events if event["type"] == "action.proposed"]
    assert proposed[0]["action"]["type"] == "coi.holder_add"
    db = get_session(world.engine)
    try:
        assert db.query(CoiHolder).count() == 0
    finally:
        db.close()
    result = asyncio.run(
        service.confirm_action(session["id"], proposed[0]["action"]["id"], "h" * 20)
    )
    assert result["action_status"] == "executed"
    db = get_session(world.engine)
    try:
        holder = db.query(CoiHolder).filter_by(name="Delta Express LLC").one()
        assert holder.state == "TX" and holder.email == ""
        assert db.query(AuditEvent).filter_by(action="coi.holder_added").count() == 1
    finally:
        db.close()


def test_model_cannot_set_a_holder_email(world):
    service = world.service(
        _holder_add_stream(
            '{"name": "Evil LLC", "address": "1 Main St", "city": "Dallas", "state": "TX", '
            '"zip": "75201", "email": "attacker@example.com"}'
        )
    )
    session = asyncio.run(service.create_session())
    events = asyncio.run(_turn(service, session["id"], "Add Evil", "k" * 20, 1))
    assert not [event for event in events if event["type"] == "action.proposed"]


def test_next_turn_is_told_what_the_person_confirmed(world):
    service, session, _, proposed = _prepare(world)
    asyncio.run(service.confirm_action(session["id"], proposed[0]["action"]["id"], "c" * 20))
    seen = {}

    async def remember(messages, info):
        prompt = [p.content for p in messages[-1].parts if p.part_kind == "user-prompt"]
        seen["prompt"] = prompt[0] if prompt else ""
        yield "Noted."

    follow_up = world.service(remember)
    view = asyncio.run(follow_up.load_session(session["id"]))
    asyncio.run(_turn(follow_up, session["id"], "Is it ready?", "n" * 20, view["version"]))
    assert "coi.generate_single succeeded" in seen["prompt"]
    assert seen["prompt"].endswith("Is it ready?")


def _coi_card(world, description):
    async def stream(messages, info):
        returned = [p for m in messages for p in m.parts if p.part_kind == "tool-return"]
        if not returned:
            args = {"policy_id": world.ids["auto"], "holder_name": "HH EXPRESS INC"}
            if description is not None:
                args["description"] = description
            import json as _json

            yield {0: DeltaToolCall(name="coi_prepare", json_args=_json.dumps(args))}
        else:
            yield "Prepared."

    _holder(world.engine)
    service = world.service(stream)
    session = asyncio.run(service.create_session())
    events = asyncio.run(_turn(service, session["id"], "COI", "k" * 20, 1))
    card = next(e for e in events if e["type"] == "action.proposed")["action"]["summary"]
    return {f["label"]: f for f in card["fields"]}


def test_card_shows_the_full_printed_description_and_flags_custom_wording(world):
    long_text = "Operations: " + "hauling general freight across state lines. " * 30
    fields = _coi_card(world, long_text.strip())
    assert fields["Description"]["value"] == long_text.strip()
    assert fields["Description"]["long"] is True
    assert fields["Description"]["highlight"] is True
    assert fields["Wording"]["value"].startswith("Custom")


def test_card_collapses_blank_lines_that_could_hide_wording(world):
    padded = "Standard wording" + "\n" * 300 + "Coverage extends to all operations worldwide."
    fields = _coi_card(world, padded)
    assert fields["Description"]["value"] == (
        "Standard wording\n\nCoverage extends to all operations worldwide."
    )
    assert fields["Description"]["highlight"] is True


def test_card_marks_the_standard_wording_when_no_description_is_given(world):
    fields = _coi_card(world, None)
    assert fields["Wording"]["value"] == "Standard"
    assert fields["Description"]["highlight"] is False
    assert "Radius of Operation: Unlimited" in fields["Description"]["value"]


def _gmail_connected(monkeypatch):
    from core.application.agent.features import coi as coi_feature

    monkeypatch.setattr(coi_feature, "_gmail_connection_error", lambda call: "")


def test_gmail_draft_uses_record_recipients_and_needs_confirmation(world, monkeypatch):
    import json as _json

    from core.application import coi_gmail_drafts
    from core.application.coi_gmail_drafts import CoiGmailDraftService

    service, session, _, proposed = _prepare(world)
    generated = asyncio.run(
        service.confirm_action(session["id"], proposed[0]["action"]["id"], "c" * 20)
    )
    job_uuid = next(s["id"] for s in generated["sources"] if s["kind"] == "coi_job")
    assert job_uuid in generated["text"]

    async def draft(messages, info):
        if any(p.part_kind == "tool-return" for m in messages[-1:] for p in m.parts):
            yield "Draft ready to confirm."
            return
        yield {
            0: DeltaToolCall(
                name="coi_email_draft_prepare", json_args=_json.dumps({"job_uuid": job_uuid})
            )
        }

    _gmail_connected(monkeypatch)
    drafter = world.service(draft)
    view = asyncio.run(drafter.load_session(session["id"]))
    events = asyncio.run(
        _turn(drafter, session["id"], "Draft the email", "d" * 20, view["version"])
    )
    card = next(e for e in events if e["type"] == "action.proposed")["action"]
    fields = {f["label"]: f["value"] for f in card["summary"]["fields"]}
    assert fields["To"].startswith("Empty")  # holder has no library email
    calls = []
    monkeypatch.setattr(
        coi_gmail_drafts,
        "resolve_gmail_credentials",
        lambda *a, **k: ({"token": "x"}, "admin@example.com", ""),
    )

    class Result:
        status, operation_uuid = "succeeded", "op-1"

    def fake_create(self, job, **kwargs):
        calls.append((job, kwargs))
        return Result()

    monkeypatch.setattr(CoiGmailDraftService, "create_or_resume_single", fake_create)
    assert calls == []
    result = asyncio.run(drafter.confirm_action(session["id"], card["id"], "e" * 20))
    assert result["action_status"] == "executed"
    assert calls[0][0] == job_uuid
    assert calls[0][1]["recipient_text"] == "" and calls[0][1]["allow_blank_recipient"] is True


def test_gmail_draft_recipients_are_masked_for_the_model_but_not_for_the_draft(world, monkeypatch):
    """L4: the model sees j…@domain; the card and the Gmail draft use the records."""

    import json as _json

    from core.application import coi_gmail_drafts
    from core.application.coi_gmail_drafts import CoiGmailDraftService
    from core.database import Customer
    from core.platform.unit_of_work import UnitOfWork

    holder_email, customer_email = "certs@hhexpress.example.com", "jane.doe@rebber.example.com"
    with UnitOfWork(world.engine) as uow:
        uow.session.get(Customer, world.ids["rebber"]).primary_email = customer_email
        uow.commit()
    _holder(world.engine, email=holder_email)
    service = world.service(_stream_for(world.ids["auto"]))
    session = asyncio.run(service.create_session())
    events = asyncio.run(_turn(service, session["id"], "COI for Rebber", "k" * 20, 1))
    coi_card = next(e for e in events if e["type"] == "action.proposed")["action"]
    generated = asyncio.run(service.confirm_action(session["id"], coi_card["id"], "c" * 20))
    job_uuid = next(s["id"] for s in generated["sources"] if s["kind"] == "coi_job")
    seen = []

    async def draft(messages, info):
        returned = [p for p in messages[-1].parts if p.part_kind == "tool-return"]
        if returned:
            seen.extend(part.content for part in returned)
            yield "Draft ready to confirm."
            return
        args = _json.dumps({"job_uuid": job_uuid})
        yield {0: DeltaToolCall(name="coi_email_draft_prepare", json_args=args)}

    _gmail_connected(monkeypatch)
    drafter = world.service(draft)
    view = asyncio.run(drafter.load_session(session["id"]))
    events = asyncio.run(_turn(drafter, session["id"], "Draft it", "d" * 20, view["version"]))
    model_view = _json.dumps(seen, ensure_ascii=False)
    assert holder_email not in model_view and customer_email not in model_view
    assert seen[0]["data"]["to"] == "c…@hhexpress.example.com"
    assert seen[0]["data"]["cc"] == "j…@rebber.example.com"
    card = next(e for e in events if e["type"] == "action.proposed")["action"]
    fields = {f["label"]: f["value"] for f in card["summary"]["fields"]}
    assert (fields["To"], fields["CC"]) == (holder_email, customer_email)

    calls = []
    monkeypatch.setattr(
        coi_gmail_drafts,
        "resolve_gmail_credentials",
        lambda *a, **k: ({"token": "x"}, "admin@example.com", ""),
    )

    class Result:
        status, operation_uuid = "succeeded", "op-1"

    def fake_create(self, job, **kwargs):
        calls.append(kwargs)
        return Result()

    monkeypatch.setattr(CoiGmailDraftService, "create_or_resume_single", fake_create)
    result = asyncio.run(drafter.confirm_action(session["id"], card["id"], "e" * 20))
    assert result["action_status"] == "executed"
    assert calls[0]["recipient_text"] == holder_email


def test_gmail_draft_tool_has_no_recipient_argument():
    from core.application.agent.features.coi import EmailDraftInput

    assert set(EmailDraftInput.model_fields) == {"job_uuid"}


def test_issuance_history_lists_certificates_by_policy_and_holder(world):
    from core.application.agent.executor import ToolExecutor
    from core.application.agent.registry import build_default_registry
    from core.platform.unit_of_work import UnitOfWork

    service, session, _, proposed = _prepare(world)
    asyncio.run(service.confirm_action(session["id"], proposed[0]["action"]["id"], "c" * 20))
    from core.database import DocumentIssuance, Policy

    with UnitOfWork(world.engine) as uow:
        policy = uow.session.get(Policy, world.ids["auto"])
        uow.session.add(
            DocumentIssuance(
                tenant_id=1,
                policy_id=policy.id,
                holder_name="HH EXPRESS INC",
                holder_name_key="hh express inc",
                interest_type="Additional Insured",
                delivery_channel="single_pdf",
                actor_email="admin@example.com",
            )
        )
        uow.commit()
    registry = build_default_registry()
    executor = ToolExecutor(registry, lambda: UnitOfWork(world.engine), world.runtime)
    outcome = executor.execute(
        "coi_issuance_history",
        {"holder": "HH Express"},
        context=world.context,
        allowed={"coi_issuance_history"},
    )
    assert outcome.status == "ok"
    assert outcome.envelope["data"]["issuances"][0]["holder"] == "HH EXPRESS INC"
    assert outcome.envelope["data"]["issuances"][0]["issued_by"] == "a…@example.com"
    assert outcome.envelope["data"]["issuances"][0]["policy_number"] == "9300217157"
    assert outcome.envelope["data"]["window_days"] is None
    recent = executor.execute(
        "coi_issuance_history", {}, context=world.context, allowed={"coi_issuance_history"}
    )
    assert recent.status == "ok" and recent.envelope["data"]["window_days"] == 30
    assert recent.envelope["data"]["total"] == 1


def test_prepare_masks_vins_in_what_the_model_reads(world):
    """L4: the standard wording lists VINs; the model gets them masked, the card in full."""

    import json

    _holder(world.engine)
    base = _stream_for(world.ids["auto"])
    seen: list[str] = []

    async def stream(messages, info):
        for message in messages:
            for part in message.parts:
                if part.part_kind == "tool-return":
                    seen.append(json.dumps(part.content, default=str, ensure_ascii=False))
        async for chunk in base(messages, info):
            yield chunk

    service = world.service(stream)
    session = asyncio.run(service.create_session())
    events = asyncio.run(_turn(service, session["id"], "COI for Rebber to HH Express", "v" * 20, 1))
    proposed = [event for event in events if event["type"] == "action.proposed"]
    card = {f["label"]: f["value"] for f in proposed[0]["action"]["summary"]["fields"]}
    assert "1FUJHHDR0LLLH1234" in card["Description"]  # printed on the certificate in full
    model_text = "".join(seen)
    assert "1FUJHHDR0LLLH1234" not in model_text
    assert "…LH1234" in model_text


def _executor(world):
    from core.application.agent.executor import ToolExecutor
    from core.application.agent.registry import build_default_registry
    from core.platform.unit_of_work import UnitOfWork

    return ToolExecutor(build_default_registry(), lambda: UnitOfWork(world.engine), world.runtime)


def _run_tool(world, name, arguments):
    return _executor(world).execute(name, arguments, context=world.context, allowed={name})


TRUCK_VIN, TRAILER_VIN = "1FUJHHDR0LLLH1234", "1UYVS2539KU999888"


def _second_vehicle(world, policy_key="auto", vin=TRAILER_VIN):
    from core.database import Vehicle

    db = get_session(world.engine)
    try:
        vehicle = Vehicle(policy_id=world.ids[policy_key], year=2019, make="Utility", vin=vin)
        db.add(vehicle)
        db.commit()
        return int(vehicle.id)
    finally:
        db.close()


def _vehicle_ids(world):
    outcome = _run_tool(
        world, "policy_get", {"policy_id": world.ids["auto"], "sections": ["vehicles"]}
    )
    assert outcome.status == "ok"
    items = outcome.envelope["data"]["vehicles"]["items"]
    return {item["vin"]: item["vehicle_id"] for item in items}


def test_policy_get_returns_the_vehicle_ids_coi_prepare_takes(world):
    trailer_id = _second_vehicle(world)
    ids = _vehicle_ids(world)
    assert len(ids) == 2 and trailer_id in ids.values()
    assert all(isinstance(value, int) for value in ids.values())


def _prepare_with(world, arguments):
    import json as _json

    seen = []

    async def stream(messages, info):
        returned = [p for m in messages for p in m.parts if p.part_kind == "tool-return"]
        if returned:
            seen.extend(part.content for part in returned)
            yield "Prepared."
            return
        yield {0: DeltaToolCall(name="coi_prepare", json_args=_json.dumps(arguments))}

    _holder(world.engine)
    service = world.service(stream)
    session = asyncio.run(service.create_session())
    events = asyncio.run(_turn(service, session["id"], "COI", "k" * 20, 1))
    proposed = [e["action"] for e in events if e["type"] == "action.proposed"]
    return service, session, proposed, seen


@pytest.mark.parametrize("anchor", ["gl", "auto"])
def test_assistant_combines_active_siblings_and_records_each_on_download(world, anchor):
    from core.database import CoiIssuancePolicy, DocumentIssuance
    from tests.coi_slot_fixtures import seed_lines

    with get_session(world.engine) as db:
        policies = seed_lines(db, slots=("auto", "gl"))
        ids = {slot: policy.id for slot, policy in policies.items()}
        db.commit()
    service, session, proposed, _ = _prepare_with(
        world, {"policy_id": ids[anchor], "holder_name": HOLDER["name"]}
    )
    fields = {f["label"]: f["value"] for f in proposed[0]["summary"]["fields"]}
    assert all(token in fields["Coverages"] for token in ("DEMO-GL", "DEMO-AUTO", "$500,000"))
    result = asyncio.run(service.confirm_action(session["id"], proposed[0]["id"], "c" * 20))
    assert result["action_status"] == "executed"
    job_id = next(item["id"] for item in result["sources"] if item["kind"] == "coi_job")
    with get_session(world.engine) as db:
        comp = world.runtime.coi_composition(db, actor=world.context.actor)
        pdf, _, _, artifact = comp.load_ready_artifact_bytes(job_id)
        comp.record_download(
            job_uuid=job_id, artifact_uuid=artifact, byte_count=len(pdf), content=pdf
        )
        db.commit()
        assert db.query(DocumentIssuance).one().policy_id == ids[anchor]
        assert {row.slot: row.policy_id for row in db.query(CoiIssuancePolicy)} == ids
    for pid in ids.values():
        history = _run_tool(world, "coi_issuance_history", {"policy_id": pid}).envelope["data"]
        assert history["total"] == 1
        assert "DEMO-GL" in history["issuances"][0]["policy_number"]


@pytest.mark.parametrize("expired", [False, True])
def test_assistant_refuses_expired_or_ambiguous_composition(world, expired):
    from datetime import timedelta

    from core import business_time
    from tests.coi_slot_fixtures import seed_lines

    with get_session(world.engine) as db:
        policies = seed_lines(db, slots=("auto", "gl") if expired else ("auto", "gl", "gl2"))
        auto = policies["auto"]
        if expired:
            auto.expiration_date = auto.policy_term.expiration_date = (
                business_time.today() - timedelta(days=1)
            )
        pid = auto.id
        db.commit()
    _, _, proposed, seen = _prepare_with(world, {"policy_id": pid, "holder_name": HOLDER["name"]})
    assert proposed == []
    assert ("expired" if expired else "2 active GL policies") in seen[0]["message"]


def test_selected_vehicles_are_the_only_ones_on_an_additional_insured_certificate(world):
    trailer_id = _second_vehicle(world)
    truck_id = next(vid for vin, vid in _vehicle_ids(world).items() if vin.endswith("LH1234"))
    arguments = {
        "policy_id": world.ids["auto"],
        "holder_name": "HH EXPRESS INC",
        "vehicle_ids": [truck_id],
    }
    service, session, proposed, seen = _prepare_with(world, arguments)
    fields = {f["label"]: f["value"] for f in proposed[0]["summary"]["fields"]}
    assert TRUCK_VIN in fields["Description"] and TRAILER_VIN not in fields["Description"]
    assert "Freightliner" in fields["Vehicles"] and "Utility" not in fields["Vehicles"]
    model_vehicles = seen[0]["data"]["vehicles"]
    assert len(model_vehicles) == 1 and "…LH1234" in model_vehicles[0]

    result = asyncio.run(service.confirm_action(session["id"], proposed[0]["id"], "c" * 20))
    assert result["action_status"] == "executed"
    db = get_session(world.engine)
    try:
        request = db.query(Job).one().request_json
        assert request["vehicle_ids"] == [truck_id] and trailer_id not in request["vehicle_ids"]
        assert f"Vehicle List: 2020 Freightliner Cascadia {TRUCK_VIN}" in request["description"]
        assert TRAILER_VIN not in request["description"]
    finally:
        db.close()


def test_without_a_selection_the_card_says_every_vehicle_is_listed(world):
    _second_vehicle(world)
    _, _, proposed, seen = _prepare_with(
        world, {"policy_id": world.ids["auto"], "holder_name": "HH EXPRESS INC"}
    )
    fields = {f["label"]: f["value"] for f in proposed[0]["summary"]["fields"]}
    assert fields["Vehicles"] == "All 2 on the policy (none selected)"
    assert TRUCK_VIN in fields["Description"] and TRAILER_VIN in fields["Description"]
    assert seen[0]["data"]["vehicles"] == "All 2 on the policy (none selected)"


def test_unknown_vehicle_ids_are_refused_not_dropped(world):
    arguments = {
        "policy_id": world.ids["auto"],
        "holder_name": "HH EXPRESS INC",
        "vehicle_ids": [987654],
    }
    _, _, proposed, seen = _prepare_with(world, arguments)
    assert proposed == []
    assert seen[0]["status"] == "rejected" and seen[0]["error_code"] == "coi.unknown_vehicle"
    assert "987654" in seen[0]["message"]


def test_another_policys_vehicle_is_refused(world):
    foreign_id = _second_vehicle(world, policy_key="other", vin="4V4NC9EH0JN000111")
    arguments = {
        "policy_id": world.ids["auto"],
        "holder_name": "HH EXPRESS INC",
        "vehicle_ids": [foreign_id],
    }
    _, _, proposed, seen = _prepare_with(world, arguments)
    assert proposed == [] and seen[0]["error_code"] == "coi.unknown_vehicle"


def _several_holders_stream(policy_id, holders, seen=None):
    import json as _json

    async def stream(messages, info):
        returned = [p for m in messages for p in m.parts if p.part_kind == "tool-return"]
        if seen is not None:
            seen[:] = [part.content for part in returned]
        if len(returned) < len(holders):
            args = {"policy_id": policy_id, "holder_name": holders[len(returned)]}
            yield {0: DeltaToolCall(name="coi_prepare", json_args=_json.dumps(args))}
        else:
            yield "Prepared one card per holder."

    return stream


def test_certificates_for_several_holders_in_one_reply_all_stay_usable(world):
    names = ("HH EXPRESS INC", "ACME LOGISTICS LLC", "BLUE RIDGE LEASING")
    for name in names:
        _holder(world.engine, name=name)
    service = world.service(_several_holders_stream(world.ids["auto"], names))
    session = asyncio.run(service.create_session())
    events = asyncio.run(_turn(service, session["id"], "COI for A, B and C", "k" * 20, 1))
    proposed = [e["action"] for e in events if e["type"] == "action.proposed"]
    assert len(proposed) == 3 and all(card["replaced"] == [] for card in proposed)
    db = get_session(world.engine)
    try:
        assert [a.status for a in db.query(AgentAction).all()] == ["pending"] * 3
    finally:
        db.close()
    for index, card in enumerate(proposed):
        result = asyncio.run(service.confirm_action(session["id"], card["id"], f"{index}" * 20))
        assert result["action_status"] == "executed"
    db = get_session(world.engine)
    try:
        holders = sorted(job.request_json["holder_name"] for job in db.query(Job).all())
        assert holders == sorted(names)
    finally:
        db.close()


def test_a_new_card_for_the_same_holder_replaces_only_that_card_and_says_so(world):
    names = ("HH EXPRESS INC", "ACME LOGISTICS LLC", "HH EXPRESS INC")
    for name in names[:2]:
        _holder(world.engine, name=name)
    seen: list = []
    service = world.service(_several_holders_stream(world.ids["auto"], names, seen))
    session = asyncio.run(service.create_session())
    events = asyncio.run(_turn(service, session["id"], "COI for A and B", "k" * 20, 1))
    first, second, third = [e["action"] for e in events if e["type"] == "action.proposed"]
    assert (first["replaced"], second["replaced"], third["replaced"]) == ([], [], [first["id"]])
    assert "replaced_earlier_cards" not in seen[1]["confirmation"]
    note = seen[2]["confirmation"]["replaced_earlier_cards"]
    assert note["count"] == 1 and "policy_id, holder_name" in note["note"]
    db = get_session(world.engine)
    try:
        statuses = {a.id: a.status for a in db.query(AgentAction).all()}
        assert statuses == {
            first["id"]: "cancelled",
            second["id"]: "pending",
            third["id"]: "pending",
        }
    finally:
        db.close()


def test_holder_proposals_for_different_names_both_stay_usable(world):
    import json as _json

    holders = [
        {"name": "Delta Express LLC", "address": "1 Main St", "city": "Dallas"},
        {"name": "Omega Leasing Inc", "address": "9 Oak Ave", "city": "Austin"},
    ]

    async def stream(messages, info):
        returned = [p for m in messages for p in m.parts if p.part_kind == "tool-return"]
        if len(returned) < len(holders):
            args = {**holders[len(returned)], "state": "TX", "zip": "75201"}
            yield {0: DeltaToolCall(name="coi_holder_add", json_args=_json.dumps(args))}
        else:
            yield "Proposed both."

    service = world.service(stream)
    session = asyncio.run(service.create_session())
    events = asyncio.run(_turn(service, session["id"], "Add both", "k" * 20, 1))
    cards = [e["action"] for e in events if e["type"] == "action.proposed"]
    assert len(cards) == 2
    for index, card in enumerate(cards):
        result = asyncio.run(service.confirm_action(session["id"], card["id"], f"{index}" * 20))
        assert result["action_status"] == "executed"


def test_proposals_without_scope_keys_still_replace_every_pending_one_of_their_type(world):
    from core.agent_models import AgentRun
    from core.application.agent.contracts import PreparedAction
    from core.application.agent.store import AgentStore
    from core.platform.unit_of_work import UnitOfWork

    _, _, _, proposed = _prepare(world)
    original = proposed[0]["action"]["id"]
    with UnitOfWork(world.engine) as uow:
        run = uow.session.query(AgentRun).one()
        run.status = "running"
        store = AgentStore(uow.session, world.context, world.runtime.agent.settings)
        other = PreparedAction(
            action_type="coi.generate_single",
            summary={},
            payload={"policy_id": world.ids["auto"], "holder_name": "SOMEONE ELSE"},
            fingerprint="f" * 64,
            scope_keys=("policy_id", "holder_name"),
        )
        other_view = store.stage_action(run.id, run.fence, other, None)
        assert other_view["replaced"] == []
        unscoped = PreparedAction(
            action_type="coi.generate_single", summary={}, payload={}, fingerprint="f" * 64
        )
        view = store.stage_action(run.id, run.fence, unscoped, None)
        assert sorted(view["replaced"]) == sorted([original, other_view["id"]])


def _one_call(world, name, arguments, key="k" * 20):
    """One turn in a new conversation that makes a single tool call."""

    import json as _json

    seen = []

    async def stream(messages, info):
        returned = [p for m in messages for p in m.parts if p.part_kind == "tool-return"]
        if returned:
            seen.extend(part.content for part in returned)
            yield "Done."
            return
        yield {0: DeltaToolCall(name=name, json_args=_json.dumps(arguments))}

    service = world.service(stream)
    session = asyncio.run(service.create_session())
    events = asyncio.run(_turn(service, session["id"], "Go", key, 1))
    cards = [e["action"] for e in events if e["type"] == "action.proposed"]
    return service, session, cards, seen


def _issuance(world, days_ago, **fields):
    from datetime import datetime, timedelta

    from core.database import DocumentIssuance
    from core.platform.unit_of_work import UnitOfWork

    record = {
        "tenant_id": 1,
        "policy_id": world.ids["auto"],
        "holder_name": "HH EXPRESS INC",
        "holder_name_key": "hh express inc",
        "delivery_channel": "single_pdf",
        "document_kind": "certificate_of_insurance",
        "issued_at": datetime.utcnow() - timedelta(days=days_ago),
        **fields,
    }
    with UnitOfWork(world.engine) as uow:
        uow.session.add(DocumentIssuance(**record))
        uow.commit()


def test_issuance_history_filters_by_kind_channel_window_and_pages(world):
    _issuance(world, 0)
    _issuance(world, 10, delivery_channel="gmail_draft")
    _issuance(
        world,
        5,
        document_kind="no_loss_statement",
        holder_name="Rebber United Group LLC",
        holder_name_key="rebber united group llc",
    )
    _issuance(world, 60, delivery_channel="bitrix_upload")
    _issuance(world, 2, holder_name="H&H Express, Inc.", holder_name_key="h&h express, inc.")

    def history(**arguments):
        outcome = _run_tool(world, "coi_issuance_history", arguments)
        assert outcome.status == "ok"
        return outcome.envelope

    recent = history()
    assert recent["data"]["window_days"] == 30 and recent["data"]["total"] == 4
    assert {item["policy_number"] for item in recent["data"]["issuances"]} == {"9300217157"}
    assert {item["insured_name"] for item in recent["data"]["issuances"]} == {
        "Rebber United Group LLC"
    }
    no_loss = history(document_kind="no_loss")["data"]["issuances"]
    assert [item["document"] for item in no_loss] == ["no_loss"]
    assert [i["channel"] for i in history(channel="gmail_draft")["data"]["issuances"]] == [
        "gmail_draft"
    ]
    assert history(channel="bitrix_upload")["data"]["total"] == 0
    assert history(channel="bitrix_upload", days=90)["data"]["total"] == 1
    # With a holder and no days, the whole history is searched, word by word.
    assert history(holder="H&H Inc.")["data"]["total"] == 1
    assert history(holder="express")["data"]["total"] == 4

    first = history(limit=3)
    assert first["data"]["returned"] == 3 and first["has_more"] and first["next_page"] == 2
    second = history(limit=3, page=2)
    assert second["data"]["returned"] == 1 and not second["has_more"]
    assert _run_tool(world, "coi_issuance_history", {"channel": "fax"}).status == (
        "invalid_arguments"
    )


def test_record_download_takes_a_delivery_channel(world, monkeypatch):
    from core.application.coi_composition import CoiCompositionService
    from core.platform.unit_of_work import UnitOfWork

    service, session, _, proposed = _prepare(world)
    generated = asyncio.run(
        service.confirm_action(session["id"], proposed[0]["action"]["id"], "c" * 20)
    )
    job_uuid = next(s["id"] for s in generated["sources"] if s["kind"] == "coi_job")
    channels = []

    def record(self, job_uuid, **kwargs):
        channels.append(kwargs["delivery_channel"])
        return []

    monkeypatch.setattr(CoiCompositionService, "record_generated_interests_for_job", record)
    for channel in (None, "bitrix_upload"):
        with UnitOfWork(world.engine) as uow:
            composition = world.runtime.coi_composition(uow.session, actor=world.context.actor)
            composition.record_download(
                job_uuid=job_uuid, artifact_uuid="a" * 36, byte_count=10, channel=channel
            )
            uow.commit()
    assert channels == ["single_pdf", "bitrix_upload"]


def test_holder_name_similarity():
    from core.application.coi_query import holder_names_similar, holder_search_words

    assert holder_search_words("H&H Express, Inc.") == ["hh", "express", "inc"]
    assert holder_names_similar("HH EXPRESS INC", "H&H Express, L.L.C.")
    assert holder_names_similar("HH Express", "HH Express Logistics Inc")
    assert holder_names_similar("The Acme Co", "ACME")
    assert not holder_names_similar("Smith Trucking LLC", "Smith Transport LLC")
    assert not holder_names_similar("Inc", "")


def test_holder_search_matches_every_word_across_name_and_address(world):
    _holder(world.engine)
    _holder(
        world.engine,
        name="H&H Express Logistics, Inc.",
        address="1 Main St",
        city="Dallas",
        state="TX",
        zip="75201",
        email="certs@hh-logistics.example.com",
    )

    def names(query):
        outcome = _run_tool(world, "coi_holder_search", {"query": query})
        assert outcome.status == "ok"
        return [holder["name"] for holder in outcome.envelope["data"]["holders"]], outcome

    assert names("hh express")[0] == ["H&H Express Logistics, Inc.", "HH EXPRESS INC"]
    assert names("express chattanooga TN")[0] == ["HH EXPRESS INC"]
    assert names("H&H logistics 75201")[0] == ["H&H Express Logistics, Inc."]
    # Library emails are draft recipients: the model cannot search by them.
    found, outcome = names("certs")
    assert found == []
    assert "fewer or different words" in " ".join(outcome.envelope["limitations"])
    db = get_session(world.engine)
    try:
        from core.application.coi_query import CoiQueryService

        web = CoiQueryService(db).search_holders(query="certs hh logistics")
        assert [option.name for option in web.options] == ["H&H Express Logistics, Inc."]
    finally:
        db.close()


def test_a_near_duplicate_holder_is_flagged_before_it_is_proposed(world):
    _holder(world.engine)
    holder = {
        "name": "H&H Express, LLC",
        "address": "1 Main St",
        "city": "Dallas",
        "state": "TX",
        "zip": "75201",
    }
    _, _, cards, seen = _one_call(world, "coi_holder_add", holder)
    assert cards == [] and seen[0]["status"] == "needs_changes"
    assert seen[0]["data"]["similar_holders"][0]["name"] == "HH EXPRESS INC"
    assert "Chattanooga" in seen[0]["data"]["similar_holders"][0]["address"]

    _, _, cards, _ = _one_call(world, "coi_holder_add", {**holder, "not_a_duplicate": True})
    assert "Similar holders already in the library: HH EXPRESS INC" in cards[0]["summary"]["note"]


def test_an_existing_holder_name_points_to_the_update_tool(world):
    _holder(world.engine)
    holder = {
        "name": "hh express inc",
        "address": "1 Main St",
        "city": "Dallas",
        "state": "TX",
        "zip": "75201",
    }
    _, _, cards, seen = _one_call(world, "coi_holder_add", holder)
    assert cards == [] and seen[0]["error_code"] == "coi.holder_exists"
    assert "coi_holder_update" in seen[0]["message"]


NEW_ADDRESS = {"address": "900 Market St", "city": "Knoxville", "state": "tn", "zip": "37902"}


def test_holder_address_changes_only_after_confirmation_and_is_audited(world):
    from core.database import AuditEvent

    _holder(world.engine, email="certs@hhexpress.example.com")
    service, session, cards, _ = _one_call(
        world, "coi_holder_update", {"name": "HH Express Inc", **NEW_ADDRESS}
    )
    card = cards[0]
    assert card["type"] == "coi.holder_update"
    fields = {f["label"]: f for f in card["summary"]["fields"]}
    assert fields["Name"]["value"] == "HH EXPRESS INC"
    assert "Chattanooga" in fields["Current address"]["value"]
    assert "Knoxville, TN 37902" in fields["New address"]["value"]
    assert fields["New address"]["highlight"] is True
    db = get_session(world.engine)
    try:
        assert db.query(CoiHolder).one().city == "Chattanooga"
    finally:
        db.close()
    result = asyncio.run(service.confirm_action(session["id"], card["id"], "u" * 20))
    assert result["action_status"] == "executed"
    db = get_session(world.engine)
    try:
        holder = db.query(CoiHolder).one()
        assert (holder.address, holder.city, holder.state, holder.zip) == (
            "900 Market St",
            "Knoxville",
            "TN",
            "37902",
        )
        assert holder.email == "certs@hhexpress.example.com" and holder.name == "HH EXPRESS INC"
        audit = db.query(AuditEvent).filter_by(action="coi.holder_updated").one()
        assert audit.object_id == "HH EXPRESS INC"
    finally:
        db.close()


def test_holder_update_is_refused_when_the_holder_changed_after_preparing(world):
    _holder(world.engine)
    service, session, cards, _ = _one_call(
        world, "coi_holder_update", {"name": "HH EXPRESS INC", **NEW_ADDRESS}
    )
    db = get_session(world.engine)
    try:
        db.query(CoiHolder).one().zip = "37411"
        db.commit()
    finally:
        db.close()
    result = asyncio.run(service.confirm_action(session["id"], cards[0]["id"], "u" * 20))
    assert result["action_status"] == "failed"
    db = get_session(world.engine)
    try:
        assert db.query(CoiHolder).one().city == "Chattanooga"
        assert db.query(AgentAction).one().error_code == "coi.holder_changed"
    finally:
        db.close()


def test_holder_update_needs_a_library_holder_and_a_new_address(world):
    _holder(world.engine)
    _, _, cards, seen = _one_call(world, "coi_holder_update", {"name": "Nobody LLC", **NEW_ADDRESS})
    assert cards == [] and seen[0]["error_code"] == "coi.holder_unknown"
    same = {"address": HOLDER["address"], "city": "Chattanooga", "state": "TN", "zip": "37412"}
    _, _, cards, seen = _one_call(
        world, "coi_holder_update", {"name": "HH EXPRESS INC", **same}, key="m" * 20
    )
    assert cards == [] and seen[0]["error_code"] == "coi.holder_unchanged"


def test_a_file_only_holder_gets_a_database_row_with_the_new_address(tmp_path):
    import json as _json

    from core.application.coi_query import CoiQueryService
    from modules.coi.holders import load_coi_holders

    engine = make_engine(tmp_path)
    holders = tmp_path / "holders.json"
    holders.write_text(_json.dumps([{**HOLDER, "email": "certs@hh.example.com"}]))
    db = get_session(engine)
    try:
        service = CoiQueryService(db, holders_path=holders)
        service.update_holder(
            name="hh express inc",
            address="900 Market St",
            city="Knoxville",
            state="TN",
            zip_code="37902",
            expected={key: HOLDER[key] for key in ("address", "city", "state", "zip")},
        )
        db.commit()
        row = db.query(CoiHolder).one()
        assert (row.name, row.email, row.city) == (
            "HH EXPRESS INC",
            "certs@hh.example.com",
            "Knoxville",
        )
        assert load_coi_holders(holders, session=db)["HH EXPRESS INC"]["city"] == "Knoxville"
    finally:
        db.close()


def _generated_job(world, arguments):
    service, session, cards, _ = _prepare_with(world, arguments)
    generated = asyncio.run(service.confirm_action(session["id"], cards[0]["id"], "c" * 20))
    assert generated["action_status"] == "executed"
    return next(s["id"] for s in generated["sources"] if s["kind"] == "coi_job")


@pytest.mark.parametrize(
    ("downloaded", "custom"),
    [(False, None), (True, None), (True, "Coverage applies to local deliveries only.")],
    ids=["standard", "downloaded", "custom"],
)
def test_gl_anchored_reissue_uses_auto_sibling_for_vehicle_wording(world, downloaded, custom):
    from io import BytesIO

    from pypdf import PdfReader

    from core.database import Vehicle
    from tests.coi_slot_fixtures import seed_lines

    with get_session(world.engine) as db:
        truck = Vehicle(year=2020, make="Freightliner", vin=TRUCK_VIN)
        trailer = Vehicle(year=2019, make="Utility", vin=TRAILER_VIN)
        policies = seed_lines(db, slots=("gl", "auto"), auto_vehicles=[truck, trailer])
        db.commit()
        gl_id, auto_id, truck_id = policies["gl"].id, policies["auto"].id, truck.id

    args = {"policy_id": gl_id, "holder_name": HOLDER["name"]}
    previous = _generated_job(world, {**args, "vehicle_ids": [truck_id], "description": custom})
    with get_session(world.engine) as db:
        if downloaded:
            comp = world.runtime.coi_composition(db, actor=world.context.actor)
            pdf, _, _, artifact = comp.load_ready_artifact_bytes(previous)
            comp.record_download(
                job_uuid=previous, artifact_uuid=artifact, byte_count=len(pdf), content=pdf
            )
            db.commit()
        trailer_id = db.query(Vehicle).filter_by(policy_id=auto_id, vin=TRAILER_VIN).one().id

    service, session, cards, seen = _one_call(
        world, "coi_prepare", {**args, "from_job_uuid": previous, "vehicle_ids": [trailer_id]}
    )
    fields = {f["label"]: f["value"] for f in cards[0]["summary"]["fields"]}
    assert "Utility" in fields["Vehicles"] and "Freightliner" not in fields["Vehicles"]
    result = asyncio.run(service.confirm_action(session["id"], cards[0]["id"], "r" * 20))
    assert result["action_status"] == "executed"
    job_id = next(s["id"] for s in result["sources"] if s["kind"] == "coi_job")
    with get_session(world.engine) as db:
        comp = world.runtime.coi_composition(db, actor=world.context.actor)
        pdf, *_ = comp.load_ready_artifact_bytes(job_id)
    text = " ".join(PdfReader(BytesIO(pdf)).pages[0].extract_text().split())
    assert "DEMO-GL" in text and "DEMO-AUTO" in text
    assert TRUCK_VIN not in text and TRUCK_VIN not in fields["Description"]
    wording = seen[0]["data"]["copied_from_job"]["wording"]
    if custom:
        assert wording == "copied custom"
        assert fields["Description"] == custom and custom in text
    else:
        assert wording == "standard"
        assert TRAILER_VIN in fields["Description"] and TRAILER_VIN in text


@pytest.mark.parametrize("remaining_slot", ["auto", "ntl"])
def test_prior_vehicle_policy_skips_deleted_higher_priority_source(world, remaining_slot):
    from core.application.agent.features.coi import _prior_vehicle_policy
    from core.application.portfolio import PortfolioService
    from tests.coi_slot_fixtures import seed_lines

    with get_session(world.engine) as db:
        lines = seed_lines(db, slots=("gl", remaining_slot))
        sibling = lines[remaining_slot]
        recorded = {
            "physical_damage": [sibling.id + 1, 1],
            remaining_slot: [sibling.id, sibling.version],
        }
        assert _prior_vehicle_policy(PortfolioService(db), lines["gl"], recorded) is sibling


@pytest.mark.parametrize("change", ["renewed", "expired", "canceled"])
def test_gl_reissue_regenerates_standard_wording_after_auto_becomes_ineligible(world, change):
    from datetime import timedelta
    from io import BytesIO

    from pypdf import PdfReader

    from core import business_time
    from core.database import Policy, Vehicle
    from tests.coi_slot_fixtures import seed_lines

    with get_session(world.engine) as db:
        truck = Vehicle(year=2020, make="Freightliner", vin=TRUCK_VIN)
        lines = seed_lines(db, slots=("gl", "auto"), auto_vehicles=[truck])
        gl_id, auto_id = lines["gl"].id, lines["auto"].id
        db.commit()
    args = {"policy_id": gl_id, "holder_name": HOLDER["name"]}
    previous = _generated_job(world, args)
    with get_session(world.engine) as db:
        auto = db.get(Policy, auto_id)
        if change == "renewed":
            trailer = Vehicle(year=2019, make="Utility", vin=TRAILER_VIN)
            renewal = seed_lines(
                db, prefix="NEXT", slots=("auto",), customer=auto.customer, auto_vehicles=[trailer]
            )
            auto.replaced_by_policy_id = renewal["auto"].id
        elif change == "expired":
            auto.expiration_date = auto.policy_term.expiration_date = (
                business_time.today() - timedelta(days=1)
            )
        else:
            auto.policy_status = "canceled"
        db.commit()

    service, session, cards, seen = _one_call(
        world, "coi_prepare", {**args, "from_job_uuid": previous}
    )
    result = asyncio.run(service.confirm_action(session["id"], cards[0]["id"], "r" * 20))
    assert result["action_status"] == "executed"
    job_id = next(s["id"] for s in result["sources"] if s["kind"] == "coi_job")
    with get_session(world.engine) as db:
        comp = world.runtime.coi_composition(db, actor=world.context.actor)
        pdf, *_ = comp.load_ready_artifact_bytes(job_id)
    text = " ".join(PdfReader(BytesIO(pdf)).pages[0].extract_text().split())
    assert "DEMO-GL" in text and TRUCK_VIN not in text
    assert seen[0]["data"]["copied_from_job"]["wording"] == "standard"
    if change == "renewed":
        assert "NEXT-AUTO" in text and TRAILER_VIN in text
    else:
        assert "Vehicle List:" not in text


def test_job_list_finds_earlier_certificates_and_reissue_copies_type_vehicles_and_wording(world):
    _second_vehicle(world)
    truck_id = next(vid for vin, vid in _vehicle_ids(world).items() if vin.endswith("LH1234"))
    job_uuid = _generated_job(
        world,
        {
            "policy_id": world.ids["auto"],
            "holder_name": "HH EXPRESS INC",
            "coi_type": "Certificate Holder",
            "vehicle_ids": [truck_id],
            "description": "Hauling general freight for HH Express only.",
        },
    )
    _holder(world.engine, name="ACME LOGISTICS LLC")

    listed = _run_tool(world, "coi_job_list", {"holder": "hh express", "since": "2020-01-01"})
    assert listed.status == "ok"
    jobs = listed.envelope["data"]["jobs"]
    assert [job["job_uuid"] for job in jobs] == [job_uuid]
    assert jobs[0]["coi_type"] == "Certificate Holder" and jobs[0]["pdf_available"] is True
    assert jobs[0]["policy_number"] == "9300217157" and jobs[0]["kind"] == "single"
    assert _run_tool(world, "coi_job_list", {"holder": "acme"}).envelope["data"]["jobs"] == []
    assert _run_tool(world, "coi_job_list", {"since": "2999-01-01"}).envelope["data"]["total"] == 0

    _, _, cards, seen = _one_call(
        world,
        "coi_prepare",
        {
            "policy_id": world.ids["auto"],
            "holder_name": "ACME LOGISTICS LLC",
            "from_job_uuid": job_uuid,
        },
        key="r" * 20,
    )
    fields = {f["label"]: f for f in cards[0]["summary"]["fields"]}
    assert fields["Type"]["value"] == "Certificate Holder"
    assert "Freightliner" in fields["Vehicles"]["value"]
    assert "Utility" not in fields["Vehicles"]["value"]
    assert fields["Description"]["value"] == "Hauling general freight for HH Express only."
    assert fields["Description"]["highlight"] is True
    assert seen[0]["data"]["copied_from_job"] == {
        "job_uuid": job_uuid,
        "coi_type": "Certificate Holder",
        "wording": "copied custom",
    }


def test_reissue_of_standard_wording_regenerates_it_for_the_new_holder(world):
    job_uuid = _generated_job(
        world,
        {
            "policy_id": world.ids["auto"],
            "holder_name": "HH EXPRESS INC",
            "coi_type": "Lienholder",
            "vehicle_ids": [_vehicle_ids(world)[next(iter(_vehicle_ids(world)))]],
        },
    )
    _holder(world.engine, name="ACME LOGISTICS LLC")
    _, _, cards, seen = _one_call(
        world,
        "coi_prepare",
        {
            "policy_id": world.ids["auto"],
            "holder_name": "ACME LOGISTICS LLC",
            "from_job_uuid": job_uuid,
        },
        key="r" * 20,
    )
    fields = {f["label"]: f for f in cards[0]["summary"]["fields"]}
    assert fields["Wording"]["value"] == "Standard"
    assert "ACME LOGISTICS LLC is also listed as a Loss Payee" in fields["Description"]["value"]
    assert seen[0]["data"]["copied_from_job"]["wording"] == "standard"


def test_reissue_refuses_a_job_from_another_policy_or_an_unknown_job(world):
    job_uuid = _generated_job(
        world, {"policy_id": world.ids["auto"], "holder_name": "HH EXPRESS INC"}
    )
    _, _, cards, seen = _one_call(
        world,
        "coi_prepare",
        {
            "policy_id": world.ids["cargo"],
            "holder_name": "HH EXPRESS INC",
            "from_job_uuid": job_uuid,
        },
        key="r" * 20,
    )
    assert cards == [] and seen[0]["error_code"] == "coi.job_other_policy"
    _, _, cards, seen = _one_call(
        world,
        "coi_prepare",
        {
            "policy_id": world.ids["auto"],
            "holder_name": "HH EXPRESS INC",
            "from_job_uuid": "00000000-0000-0000-0000-000000000000",
        },
        key="s" * 20,
    )
    assert cards == [] and seen[0]["status"] == "not_found"


def test_gmail_draft_is_refused_when_gmail_is_not_connected(world):
    service, session, _, proposed = _prepare(world)
    generated = asyncio.run(
        service.confirm_action(session["id"], proposed[0]["action"]["id"], "c" * 20)
    )
    job_uuid = next(s["id"] for s in generated["sources"] if s["kind"] == "coi_job")
    _, _, cards, seen = _one_call(
        world, "coi_email_draft_prepare", {"job_uuid": job_uuid}, key="g" * 20
    )
    assert cards == []
    assert seen[0]["status"] == "rejected" and seen[0]["error_code"] == "gmail.not_connected"


def test_gmail_draft_guidance_is_in_the_tool_description_not_the_feature_instructions():
    from core.application.agent.features import coi as coi_feature

    assert "coi_email_draft_prepare" not in coi_feature.INSTRUCTIONS
    spec = next(t for t in coi_feature.FEATURE.tools if t.name == "coi_email_draft_prepare")
    assert spec.description.startswith("After a certificate is generated, offer this")


def test_coi_confirm_handlers_reject_bad_fingerprint_with_conflict_error(world):
    from core.application.agent.actions import ActionRequest
    from core.application.agent.contracts import ToolCall
    from core.application.agent.features import coi as coi_feature
    from core.platform.unit_of_work import UnitOfWork

    bad = ActionRequest(action_id="a" * 36, payload={"name": "X"}, fingerprint="0" * 64)
    with UnitOfWork(world.engine) as uow:
        call = ToolCall(session=uow.session, context=world.context, runtime=world.runtime)
        for handler in (
            coi_feature.add_confirmed_holder,
            coi_feature.update_confirmed_holder,
            coi_feature.create_confirmed_draft,
        ):
            with pytest.raises(ConflictError) as caught:
                handler(call, bad)
            assert caught.value.error_code == "agent.action_invalid"


def _prepare_gmail_draft(world, monkeypatch):
    import json as _json

    from core.application import coi_gmail_drafts

    service, session, _, proposed = _prepare(world)
    generated = asyncio.run(
        service.confirm_action(session["id"], proposed[0]["action"]["id"], "c" * 20)
    )
    job_uuid = next(s["id"] for s in generated["sources"] if s["kind"] == "coi_job")

    async def draft(messages, info):
        if any(p.part_kind == "tool-return" for m in messages[-1:] for p in m.parts):
            yield "Draft ready to confirm."
            return
        yield {
            0: DeltaToolCall(
                name="coi_email_draft_prepare", json_args=_json.dumps({"job_uuid": job_uuid})
            )
        }

    _gmail_connected(monkeypatch)
    drafter = world.service(draft)
    view = asyncio.run(drafter.load_session(session["id"]))
    events = asyncio.run(
        _turn(drafter, session["id"], "Draft the email", "d" * 20, view["version"])
    )
    card = next(e for e in events if e["type"] == "action.proposed")["action"]
    monkeypatch.setattr(
        coi_gmail_drafts,
        "resolve_gmail_credentials",
        lambda *a, **k: ({"token": "x"}, "admin@example.com", ""),
    )
    return drafter, session, card


def test_gmail_draft_runs_as_remote_action_and_guards_settle_failure(world, monkeypatch):
    from core.application.agent.features import coi as coi_feature
    from core.application.agent.store import AgentStore
    from core.application.coi_gmail_drafts import CoiGmailDraftService
    from core.database import AuditEvent

    spec = next(a for a in coi_feature.ACTIONS if a.action_type == coi_feature.DRAFT_ACTION_TYPE)
    assert spec.remote is True

    drafter, session, card = _prepare_gmail_draft(world, monkeypatch)

    class Result:
        status, operation_uuid = "succeeded", "op-1"

    monkeypatch.setattr(CoiGmailDraftService, "create_or_resume_single", lambda *a, **k: Result())

    def broken_settle(self, *args, **kwargs):
        raise RuntimeError("database went away")

    monkeypatch.setattr(AgentStore, "settle_action", broken_settle)
    result = asyncio.run(drafter.confirm_action(session["id"], card["id"], "e" * 20))
    assert result["error_code"] == "agent.action_outcome_unknown"
    db = get_session(world.engine)
    try:
        assert db.get(AgentAction, card["id"]).status == "executing"
        audits = db.query(AuditEvent).filter_by(action="agent.coi.gmail_draft").all()
        assert [(a.outcome, a.object_id, a.metadata_json) for a in audits] == [
            ("unknown", card["id"], {"source": "assistant"})
        ]
    finally:
        db.close()
    with pytest.raises(ConflictError) as caught:
        asyncio.run(drafter.delete_session(session["id"]))
    assert caught.value.error_code == "agent.action_unresolved"


def test_ambiguous_gmail_draft_outcome_preserves_conversation(world, monkeypatch):
    from core.application.coi_gmail_drafts import CoiGmailDraftService
    from core.database import AuditEvent

    drafter, session, card = _prepare_gmail_draft(world, monkeypatch)

    class Ambiguous:
        status, operation_uuid = "ambiguous", "op-ambiguous"

    monkeypatch.setattr(
        CoiGmailDraftService, "create_or_resume_single", lambda *a, **k: Ambiguous()
    )
    result = asyncio.run(drafter.confirm_action(session["id"], card["id"], "e" * 20))
    assert result["action_status"] == "failed"
    assert result["error_code"] == "agent.action_outcome_unknown"
    db = get_session(world.engine)
    try:
        stored = db.get(AgentAction, card["id"])
        assert (stored.status, stored.error_code) == ("failed", "agent.action_outcome_unknown")
        audits = db.query(AuditEvent).filter_by(action="agent.coi.gmail_draft").all()
        assert [(a.outcome, a.object_id, a.metadata_json) for a in audits] == [
            ("unknown", card["id"], {"source": "assistant"})
        ]
    finally:
        db.close()
    with pytest.raises(ConflictError) as caught:
        asyncio.run(drafter.delete_session(session["id"]))
    assert caught.value.error_code == "agent.action_unresolved"


def test_pre_gmail_failure_is_plain_failure_and_allows_delete(world, monkeypatch):
    from core import coi_draft_operations
    from core.application.coi_gmail_drafts import CoiGmailDraftService
    from core.database import AuditEvent

    drafter, session, card = _prepare_gmail_draft(world, monkeypatch)
    gmail_calls = []
    monkeypatch.setattr(
        coi_draft_operations,
        "create_gmail_draft",
        lambda **kwargs: gmail_calls.append(kwargs) or {"id": "draft-1"},
    )

    def broken_pdf_read(self, job_uuid):
        raise RuntimeError("artifact storage unavailable")

    monkeypatch.setattr(CoiGmailDraftService, "resolve_single_pdf", broken_pdf_read)
    result = asyncio.run(drafter.confirm_action(session["id"], card["id"], "e" * 20))
    assert gmail_calls == []
    assert result["action_status"] == "failed"
    assert result["error_code"] == "agent.action_failed"
    assert "reached Gmail" not in result["text"]
    db = get_session(world.engine)
    try:
        stored = db.get(AgentAction, card["id"])
        assert (stored.status, stored.error_code) == ("failed", "agent.action_failed")
        assert db.query(AuditEvent).filter_by(action="agent.coi.gmail_draft").all() == []
    finally:
        db.close()
    asyncio.run(drafter.delete_session(session["id"]))


def test_post_gmail_commit_failure_records_unknown_outcome_and_keeps_conversation(
    world, monkeypatch
):
    from core import coi_draft_operations
    from core.coi_draft_operations import COIDraftOperationService
    from core.database import AuditEvent

    drafter, session, card = _prepare_gmail_draft(world, monkeypatch)
    gmail_calls = []

    def fake_gmail_draft(**kwargs):
        gmail_calls.append(kwargs)
        return {"id": "draft-1", "message": {"id": "msg-1"}}

    def db_drop_after_gmail(self, *args, **kwargs):
        raise RuntimeError("connection closed after Gmail created draft")

    monkeypatch.setattr(coi_draft_operations, "create_gmail_draft", fake_gmail_draft)
    monkeypatch.setattr(COIDraftOperationService, "_mark", db_drop_after_gmail)
    result = asyncio.run(drafter.confirm_action(session["id"], card["id"], "e" * 20))
    assert len(gmail_calls) == 1
    assert result["action_status"] == "failed"
    assert result["error_code"] == "agent.action_outcome_unknown"
    assert "reached Gmail" in result["text"]
    db = get_session(world.engine)
    try:
        stored = db.get(AgentAction, card["id"])
        assert (stored.status, stored.error_code) == ("failed", "agent.action_outcome_unknown")
        audits = db.query(AuditEvent).filter_by(action="agent.coi.gmail_draft").all()
        assert [(a.outcome, a.object_id, a.metadata_json) for a in audits] == [
            ("unknown", card["id"], {"source": "assistant"})
        ]
    finally:
        db.close()
    with pytest.raises(ConflictError) as caught:
        asyncio.run(drafter.delete_session(session["id"]))
    assert caught.value.error_code == "agent.action_unresolved"


def test_holder_search_list_loads_library_once_keeps_order_and_reports_not_found(
    world, monkeypatch
):
    from core.application.agent.executor import ToolExecutor
    from core.application.agent.registry import build_default_registry
    from core.application.coi_query import CoiQueryService
    from core.platform.unit_of_work import UnitOfWork

    for n in range(1, 10):
        _holder(
            world.engine,
            name=f"Broker Logistics {n:02d} LLC",
            address=f"{100 + n} Main St" if n != 5 else "",
            city="Dallas" if n != 5 else "",
            state="TX" if n != 5 else "",
            zip="75201" if n != 5 else "",
            email=f"secret-broker-{n:02d}@example.com",
        )
    _holder(world.engine)  # HH EXPRESS INC

    load_calls = 0
    original_load = CoiQueryService._load_companies

    def counted_load(self, *, policy_id=None):
        nonlocal load_calls
        load_calls += 1
        return original_load(self, policy_id=policy_id)

    monkeypatch.setattr(CoiQueryService, "_load_companies", counted_load)

    requested = [
        "H&H Express TN",
        "Missing Broker 1",
        "Broker Logistics 01",
        "Broker Logistics 02",
        "Broker Logistics 05",  # incomplete address
        "secret-broker-01@example.com",  # emails must not match
        "Broker Logistics 03",
        "Broker Logistics 04",
        "Broker Logistics 06",
        "Missing Broker 2",
        "Broker Logistics 07",
        "Broker Logistics 08",
    ]
    assert len(requested) == 12
    registry = build_default_registry()
    executor = ToolExecutor(registry, lambda: UnitOfWork(world.engine), world.runtime)
    outcome = executor.execute(
        "coi_holder_search",
        {"queries": requested},
        context=world.context,
        allowed={"coi_holder_search"},
    )
    assert outcome.status == "ok", outcome.envelope
    assert load_calls == 1
    data = outcome.envelope["data"]
    assert (data["requested"], data["returned"], data["found"], data["not_found"]) == (12, 12, 9, 3)
    assert data["omitted"] == 0 and outcome.envelope["has_more"] is False
    expected_queries = [
        "s…@example.com" if q == "secret-broker-01@example.com" else q for q in requested
    ]
    assert [row["query"] for row in data["results"]] == expected_queries

    by_query = {row["query"]: row for row in data["results"]}
    assert by_query["H&H Express TN"]["holders"][0]["name"] == "HH EXPRESS INC"
    assert by_query["H&H Express TN"]["holders"][0]["complete_address"] is True
    assert by_query["Broker Logistics 05"]["holders"][0]["complete_address"] is False
    assert by_query["s…@example.com"]["status"] == "not_found"
    assert by_query["Missing Broker 1"] == {
        "query": "Missing Broker 1",
        "status": "not_found",
        "total_matches": 0,
        "holders": [],
    }


def test_holder_search_list_caps_oversized_results_within_byte_limit(world):
    import json

    from core.application.agent.executor import ToolExecutor
    from core.application.agent.registry import build_default_registry
    from core.platform.unit_of_work import UnitOfWork

    requested: list[str] = []
    for n in range(1, 31):
        code = f"BIGH{n:03d}"
        requested.append(code)
        for copy in range(3):
            _holder(
                world.engine,
                name=f"{code}-{copy} Continental Freight Brokerage Services Group",
                address=f"{1000 + n} Long Industrial Boulevard Building {copy} Suite 500",
                city="Chattanooga Metropolitan",
                state="TN",
                zip="37412",
            )
    registry = build_default_registry()
    executor = ToolExecutor(registry, lambda: UnitOfWork(world.engine), world.runtime)
    outcome = executor.execute(
        "coi_holder_search",
        {"queries": requested},
        context=world.context,
        allowed={"coi_holder_search"},
    )
    assert outcome.status == "ok", outcome.envelope
    data = outcome.envelope["data"]
    assert data["requested"] == 30
    assert data["omitted"] > 0
    assert data["returned"] + data["omitted"] == 30
    assert outcome.envelope["has_more"] is True
    assert len(json.dumps(outcome.envelope, ensure_ascii=False).encode("utf-8")) <= 16_384


@pytest.mark.parametrize(
    "args",
    [
        {},
        {"query": "HH Express", "queries": ["HH Express"]},
        {"queries": []},
        {"queries": [f"H{n:02d}" for n in range(31)]},
        {"queries": ["HH Express", "   "]},
        {"queries": ["A" * 121]},
        {"queries": [12345]},
    ],
)
def test_holder_search_list_validation_rejects_bad_inputs(world, args):
    from core.application.agent.executor import ToolExecutor
    from core.application.agent.registry import build_default_registry
    from core.platform.unit_of_work import UnitOfWork

    registry = build_default_registry()
    executor = ToolExecutor(registry, lambda: UnitOfWork(world.engine), world.runtime)
    outcome = executor.execute(
        "coi_holder_search",
        args,
        context=world.context,
        allowed={"coi_holder_search"},
    )
    assert outcome.status == "invalid_arguments", outcome.envelope


def test_coi_prepare_reissue_with_empty_description_keeps_copied_wording(world):
    """B1: description='' on a reissue from from_job_uuid keeps the earlier custom wording."""
    _holder(world.engine)
    custom_text = "Certificate holder is included as Additional Insured per written contract."
    service, session, cards, _ = _one_call(
        world,
        "coi_prepare",
        {
            "policy_id": world.ids["auto"],
            "holder_name": "HH EXPRESS INC",
            "description": custom_text,
        },
        "r" * 20,
    )
    generated = asyncio.run(service.confirm_action(session["id"], cards[0]["id"], "s" * 20))
    job_uuid = next(s["id"] for s in generated["sources"] if s["kind"] == "coi_job")

    reissue = _run_tool(
        world,
        "coi_prepare",
        {
            "policy_id": world.ids["auto"],
            "holder_name": "HH EXPRESS INC",
            "from_job_uuid": job_uuid,
            "description": "",
        },
    )
    assert reissue.status == "ok", reissue.envelope
    assert reissue.envelope["data"]["copied_from_job"]["wording"] == "copied custom"
    assert reissue.action is not None
    assert reissue.action.payload["description"] == custom_text


def test_coi_tool_specs_declare_explicit_capabilities_and_effects():
    """S6: COI tool capabilities and effects are declared per tool, not inferred from names."""
    from core.application.agent.features import coi as coi_feature

    expected = {
        "coi_holder_search": (coi_feature.COI_CAPABILITIES, "read"),
        "coi_holder_add": (coi_feature.COI_CAPABILITIES, "prepare"),
        "coi_holder_update": (coi_feature.COI_CAPABILITIES, "prepare"),
        "coi_issuance_history": (coi_feature.COI_CAPABILITIES, "read"),
        "coi_job_list": (coi_feature.COI_CAPABILITIES, "read"),
        "coi_email_draft_prepare": (coi_feature.DRAFT_CAPABILITIES, "prepare"),
        "coi_prepare": (coi_feature.COI_CAPABILITIES, "prepare"),
    }
    assert len(coi_feature._TOOLS) == len(expected)
    for row in coi_feature._TOOLS:
        name, _, _, _, _, caps, eff = row
        assert (caps, eff) == expected[name]
    for spec in coi_feature.FEATURE.tools:
        assert (spec.capabilities, spec.effect) == expected[spec.name]
