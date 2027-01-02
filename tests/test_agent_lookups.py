"""Assistant search coverage, renewals and customer reads (synthetic SQLite, no provider)."""

from datetime import datetime, timedelta

import pytest

from core import business_time
from core.application.agent.executor import ToolExecutor
from core.application.agent.registry import build_default_registry
from core.application.party_contacts import PartyContactService
from core.application.policy_query import PolicyQueryService
from core.contact_points import contact_point_inputs
from core.database import (
    Customer,
    CustomerEntity,
    DocumentIssuance,
    Party,
    Policy,
    PolicyRelationship,
    get_session,
)
from tests.agent_support import (
    add_user,
    context_for,
    make_engine,
    seed_policies,
    unit_of_work_factory,
)

TOOLS = {
    "policy_search",
    "policy_get",
    "policy_compare",
    "policy_list",
    "policies_expiring",
    "customer_search",
    "customer_get",
}


@pytest.fixture
def world(tmp_path):
    """The shared seed plus an address, a phone, a near-miss number and renewal links.

    9300217157 (auto) renews DF-0001 and is itself renewed by RN-1. CG-7713
    (cargo) has no prior term. 9300217157-2 is an unlinked policy whose number
    contains the auto policy's number.
    """

    engine = make_engine(tmp_path)
    ids = seed_policies(engine)
    today = business_time.today()
    session = get_session(engine)
    try:
        auto = session.get(Policy, ids["auto"])
        auto.insured_address, auto.insured_city = "5074 Lindora Dr", "Columbus"
        auto.insured_state_code, auto.insured_zip = "OH", "43232"
        auto.bitrix_premium = "$19,000.00"
        cargo = session.get(Policy, ids["cargo"])
        cargo.state, cargo.bitrix_deal_id = "OK", "4242"
        near = Policy(
            policy_number="9300217157-2",
            insured_name="Near Miss Trucking LLC",
            carrier_name="Progressive",
            effective_date=today - timedelta(days=30),
            expiration_date=today + timedelta(days=335),
        )
        renewal = Policy(
            customer_id=ids["rebber"],
            policy_number="RN-1",
            insured_name="Rebber United Group LLC",
            carrier_name="Progressive",
            policy_type="commercial_auto",
            effective_date=today + timedelta(days=20),
            expiration_date=today + timedelta(days=385),
        )
        old = Policy(
            customer_id=ids["rebber"],
            policy_number="RB-OLD",
            insured_name="Rebber Old Name LLC",
            effective_date=today - timedelta(days=800),
            expiration_date=today - timedelta(days=435),
        )
        orphan = Customer(full_name="Orphan Hauling LLC")
        percent = Customer(full_name="100% Haulers")
        thousand = Customer(full_name="1000 Haulers")
        session.add_all([near, renewal, old, orphan, percent, thousand])
        session.flush()
        session.add_all(
            [
                PolicyRelationship(
                    policy_id=auto.id,
                    related_policy_id=ids["other"],
                    relationship_type="renewal",
                    confidence="confirmed",
                ),
                PolicyRelationship(
                    policy_id=renewal.id,
                    related_policy_id=auto.id,
                    relationship_type="renewal",
                    confidence="confirmed",
                ),
                DocumentIssuance(
                    policy_id=auto.id,
                    holder_name="HH Express Inc",
                    holder_name_key="hh express inc",
                    delivery_channel="download",
                ),
                *(
                    CustomerEntity(customer_id=ids["rebber"], entity_name=f"Rebber DBA {n:02d}")
                    for n in range(25)
                ),
            ]
        )
        person = Party(
            tenant_id=1,
            party_type="person",
            legal_name="Rebber Owner",
            display_name="Rebber Owner",
            status="active",
        )
        session.add(person)
        session.flush()
        session.get(Customer, ids["rebber"]).party_id = person.id
        PartyContactService(session).sync_source_points(
            tenant_id=1,
            party_id=person.id,
            source="bitrix",
            points=contact_point_inputs([("555-201-7788", "WORK")], []),
            seen_at=datetime(2026, 9, 29),
            complete=True,
        )
        session.commit()
        ids.update(near=near.id, renewal=renewal.id, old=old.id)
    finally:
        session.close()
    executor = ToolExecutor(build_default_registry(), unit_of_work_factory(engine))
    return engine, ids, context_for(add_user(engine)), executor


def run(world, name, args):
    _, _, context, executor = world
    return executor.execute(name, args, context=context, allowed=TOOLS)


def found(outcome) -> dict[str, list[str]]:
    return {row["policy_number"]: row["matched_on"] for row in outcome.envelope["data"]["policies"]}


@pytest.mark.parametrize(
    ("query", "field"),
    [
        ("Ayaz", "driver_name"),
        ("lindora", "insured_address"),
        ("Columbus", "insured_city"),
        ("43232", "insured_zip"),
        ("oh", "insured_state"),
    ],
)
def test_search_finds_drivers_and_the_insured_address(world, query, field):
    assert found(run(world, "policy_search", {"query": query})) == {"9300217157": [field]}
    assert found(run(world, "policy_list", {"query": query})) == {"9300217157": [field]}


def test_a_state_matches_whole_and_the_policy_state_too(world):
    assert found(run(world, "policy_search", {"query": "OK"})) == {"CG-7713": ["policy_state"]}
    # One letter of a state code is not a state (it still matches other text).
    partial = found(run(world, "policy_list", {"query": "O"}))
    assert "insured_state" not in partial["9300217157"]
    assert "policy_state" not in partial["CG-7713"]


def test_phone_search_names_the_contact_point(world):
    outcome = run(world, "policy_search", {"query": "(555) 201-7788"})
    matches = found(outcome)
    assert set(matches) == {"9300217157", "CG-7713", "RN-1", "RB-OLD"}
    assert all(fields == ["customer_contact_point"] for fields in matches.values())


def test_a_single_exact_number_is_named_among_partial_matches(world):
    _, ids, _, _ = world
    outcome = run(world, "policy_search", {"query": "9300-217157"})
    data = outcome.envelope["data"]
    assert data["total_matches"] == 2
    assert data["exact_policy_number_match_id"] == ids["auto"]
    limitations = " ".join(outcome.envelope["limitations"])
    assert "Only policy 9300217157" in limitations
    assert "Several records match" not in limitations
    by_name = run(world, "policy_search", {"query": "Rebber United"})
    assert "exact_policy_number_match_id" not in by_name.envelope["data"]
    assert any("Several records match" in note for note in by_name.envelope["limitations"])


def test_dot_numbers_are_reported_as_not_searchable(world):
    outcome = run(world, "policy_search", {"query": "USDOT 1234567"})
    assert outcome.envelope["data"]["total_matches"] == 0
    assert any("DOT and MC" in note for note in outcome.envelope["limitations"])


def test_policy_get_summary_has_customer_address_parts_and_bitrix_premium(world):
    _, ids, _, _ = world
    data = run(world, "policy_get", {"policy_id": ids["auto"]}).envelope["data"]
    summary = data["summary"]
    assert summary["customer_id"] == ids["rebber"]
    assert summary["customer_name"] == "Rebber United Group LLC"
    assert (
        summary["insured_street"],
        summary["insured_city"],
        summary["insured_state"],
        summary["insured_zip"],
    ) == ("5074 Lindora Dr", "Columbus", "OH", "43232")
    assert summary["premium_as_recorded"] == "$18,430.00"
    assert summary["bitrix_premium"] == "$19,000.00"
    assert "policy_state" in data["summary_not_recorded"]
    assert data["renewal"] == {
        "prior_policy_id": ids["other"],
        "renewed_by_policy_id": ids["renewal"],
    }


def test_missing_contacts_point_to_the_bitrix_deal(world):
    _, ids, _, _ = world
    outcome = run(world, "policy_get", {"policy_id": ids["cargo"], "sections": ["contacts"]})
    assert outcome.envelope["data"]["contacts"] == {
        "emails": [],
        "phones": [{"value": "…7788", "source": "servicing_customer"}],
    }
    assert any("crm_deal_contacts" in note for note in outcome.envelope["limitations"])


def test_expiring_policies_show_recorded_renewals(world):
    _, ids, _, _ = world
    data = run(world, "policies_expiring", {"days": 30}).envelope["data"]
    assert data["renewal_recorded_total"] == 1
    (row,) = data["policies"]
    assert row["policy_id"] == ids["auto"]
    assert row["renewal_recorded"] is True
    assert row["renewed_by_policy_id"] == ids["renewal"]
    assert row["prior_policy_id"] == ids["other"]
    pending = run(world, "policies_expiring", {"days": 30, "exclude_renewed": True})
    assert pending.envelope["data"]["total"] == 0
    assert pending.envelope["data"]["renewal_recorded_total"] == 1


def test_compare_refuses_a_policy_that_was_renewed(world):
    _, ids, _, _ = world
    outcome = run(world, "policy_compare", {"policy_id": ids["auto"]})
    assert outcome.status == "rejected"
    assert outcome.envelope["error_code"] == "policy.has_successor"
    message = str(outcome.envelope)
    assert f"policy_id={ids['renewal']}" in message
    assert f"other_policy_id={ids['other']}" in message
    renewal = run(world, "policy_compare", {"policy_id": ids["renewal"]})
    assert renewal.envelope["data"]["older_policy_id"] == ids["auto"]
    explicit = run(
        world, "policy_compare", {"policy_id": ids["auto"], "other_policy_id": ids["other"]}
    )
    assert explicit.status == "ok"


def test_compare_without_a_prior_term_points_to_history(world):
    _, ids, _, _ = world
    outcome = run(world, "policy_compare", {"policy_id": ids["cargo"]})
    assert outcome.envelope["error_code"] == "policy.no_prior_term"
    assert "policy_history" in str(outcome.envelope)


def test_renewal_links_follow_replacements_both_ways(world):
    engine, ids, _, _ = world
    session = get_session(engine)
    try:
        session.get(Policy, ids["cargo"]).replaced_by_policy_id = ids["near"]
        session.flush()
        links = PolicyQueryService(session).renewal_links([ids["cargo"], ids["near"]])
    finally:
        session.rollback()
        session.close()
    assert links == {ids["cargo"]: (None, ids["near"]), ids["near"]: (ids["cargo"], None)}


def test_customer_search_explains_an_empty_result(world):
    orphan = run(world, "customer_search", {"query": "Orphan Hauling"})
    data = orphan.envelope["data"]
    assert data["total_matches"] == 0
    assert data["customers_without_policies_matching"] == 1
    assert any("include_without_policies" in note for note in orphan.envelope["limitations"])
    unlinked = run(world, "customer_search", {"query": "Near Miss"})
    assert unlinked.envelope["data"]["unlinked_policies_matching"] == 1
    assert any("policy_search" in note for note in unlinked.envelope["limitations"])
    found_one = run(world, "customer_search", {"query": "Delta"})
    assert "unlinked_policies_matching" not in found_one.envelope["data"]


def test_customer_search_treats_percent_and_underscore_literally(world):
    outcome = run(world, "customer_search", {"query": "100%", "include_without_policies": True})
    assert [row["full_name"] for row in outcome.envelope["data"]["customers"]] == ["100% Haulers"]
    underscore = run(world, "customer_search", {"query": "1_0", "include_without_policies": True})
    assert underscore.envelope["data"]["total_matches"] == 0


def test_customer_get_counts_filters_and_caps(world):
    _, ids, _, _ = world
    data = run(world, "customer_get", {"customer_id": ids["rebber"]}).envelope["data"]
    policies = data["policies"]
    assert policies["total"] == 4
    assert policies["active"] == 2
    assert policies["by_status"] == {"active": 2, "expired": 1, "future": 1}
    assert {item["insured_name"] for item in policies["items"]} >= {"Rebber Old Name LLC"}
    premiums = {item["policy_number"]: item["premium_as_recorded"] for item in policies["items"]}
    assert premiums["9300217157"] == "$18,430.00"
    assert data["certificates"] == {"issued_total": 1, "issued_last_365_days": 1}
    assert data["entities_total"] == 25 and len(data["entities"]) == 20
    expired = run(world, "customer_get", {"customer_id": ids["rebber"], "status": "inactive"})
    listed = expired.envelope["data"]["policies"]
    assert [item["policy_number"] for item in listed["items"]] == ["RB-OLD"]
    assert listed["listed_total"] == 1 and listed["total"] == 4


def test_prompt_lets_a_tool_result_name_the_fallback():
    from core.application.agent.prompt import BASE_INSTRUCTIONS

    text = " ".join(BASE_INSTRUCTIONS.split())
    assert "never guess it or take it from a similar record" in text
    assert "Look in another tool only when a tool result names it." in text
    assert "do not search other tools" not in text


def test_policy_search_list_runs_one_query_keeps_order_and_marks_exact_match(world):
    from sqlalchemy import event

    engine, ids, _, _ = world
    today = business_time.today()
    session = get_session(engine)
    try:
        for n in range(1, 7):
            session.add(
                Policy(
                    customer_id=ids["delta"],
                    policy_number=f"SYN-700{n}",
                    insured_name=f"Synthetic Hauling {n} LLC",
                    carrier_name="Northland",
                    policy_type="commercial_auto",
                    effective_date=today - timedelta(days=30),
                    expiration_date=today + timedelta(days=335),
                )
            )
        session.commit()
    finally:
        session.close()

    requested = [
        "9300-217157",  # compact match + near miss 9300217157-2
        "MISSING-01",
        "SYN7001",  # compact match against SYN-7001
        "SYN-7002",
        "1FUJHHDR0LLLH1234",  # VIN match
        "MISSING-02",
        "SYN-7003",
        "SYN-7004",
        "(555) 201-7788",  # contact point match
        "SYN-7005",
        "SYN-7006",
        "USDOT 9999999",  # not found + DOT note
    ]
    assert len(requested) == 12

    sql_statements: list[str] = []

    def record_sql(conn, cursor, statement, parameters, context, executemany):
        sql_statements.append(statement)

    event.listen(engine, "before_cursor_execute", record_sql)
    try:
        outcome = run(world, "policy_search", {"queries": requested})
    finally:
        event.remove(engine, "before_cursor_execute", record_sql)

    assert outcome.status == "ok", outcome.envelope
    data = outcome.envelope["data"]
    assert (data["requested"], data["returned"], data["found"], data["not_found"]) == (12, 12, 9, 3)
    assert data["omitted"] == 0 and outcome.envelope["has_more"] is False
    assert [row["query"] for row in data["results"]] == requested

    policy_selects = [s for s in sql_statements if "FROM policies" in s]
    assert len(policy_selects) == 1

    by_query = {row["query"]: row for row in data["results"]}
    assert by_query["9300-217157"]["exact_policy_number_match_id"] == ids["auto"]
    assert by_query["9300-217157"]["policies"][0]["policy_id"] == ids["auto"]
    assert by_query["9300-217157"]["policies"][0]["exact_policy_number_match"] is True
    assert by_query["SYN7001"]["policies"][0]["policy_number"] == "SYN-7001"
    assert by_query["SYN7001"]["policies"][0]["exact_policy_number_match"] is True
    assert by_query["1FUJHHDR0LLLH1234"]["policies"][0]["matched_on"] == ["vin"]
    assert "customer_contact_point" in by_query["(555) 201-7788"]["policies"][0]["matched_on"]
    for missing in ("MISSING-01", "MISSING-02", "USDOT 9999999"):
        assert by_query[missing] == {
            "query": missing,
            "status": "not_found",
            "total_matches": 0,
            "policies": [],
        }
    assert any("DOT and MC" in note for note in outcome.envelope["limitations"])


def test_policy_search_list_caps_oversized_results_within_byte_limit(world):
    import json

    engine, ids, _, _ = world
    today = business_time.today()
    requested: list[str] = []
    session = get_session(engine)
    try:
        for n in range(1, 31):
            code = f"BIGP{n:03d}"
            requested.append(code)
            for copy in range(3):
                session.add(
                    Policy(
                        customer_id=ids["delta"],
                        policy_number=f"{code}-{copy}",
                        insured_name=f"Long Interstate Commercial Trucking Group {n:02d}-{copy} "
                        + ("Alpha " * 15),
                        business_name=f"DBA Wide Carrier Freight Services {n:02d}-{copy} "
                        + ("Beta " * 12),
                        carrier_name="Progressive Commercial Insurance Company",
                        policy_type="commercial_auto",
                        effective_date=today - timedelta(days=10),
                        expiration_date=today + timedelta(days=355),
                    )
                )
        session.commit()
    finally:
        session.close()

    outcome = run(world, "policy_search", {"queries": requested})
    assert outcome.status == "ok", outcome.envelope
    data = outcome.envelope["data"]
    assert data["requested"] == 30
    assert data["omitted"] > 0
    assert data["returned"] + data["omitted"] == 30
    assert data["found"] + data["not_found"] == data["returned"]
    assert outcome.envelope["has_more"] is True
    assert outcome.envelope["next_page"] is None
    assert len(json.dumps(outcome.envelope, ensure_ascii=False).encode("utf-8")) <= 24_576
    kept_ids = {p["policy_id"] for row in data["results"] for p in row["policies"]}
    assert {ev["id"] for ev in outcome.envelope["evidence"]} == kept_ids


@pytest.mark.parametrize(
    "args",
    [
        {},
        {"query": "9300217157", "queries": ["9300217157"]},
        {"queries": ["9300217157"], "page": 2},
        {"queries": []},
        {"queries": [f"P{n:03d}" for n in range(31)]},
        {"queries": ["9300217157", "   "]},
        {"queries": ["A" * 201]},
        {"queries": [9300217157]},
    ],
)
def test_policy_search_list_validation_rejects_bad_inputs(world, args):
    outcome = run(world, "policy_search", args)
    assert outcome.status == "invalid_arguments", outcome.envelope


def test_customer_search_list_runs_one_query_keeps_order_and_reports_not_found(world):
    from sqlalchemy import event

    engine, _, _, _ = world
    today = business_time.today()
    session = get_session(engine)
    try:
        for n in range(1, 9):
            cust = Customer(full_name=f"Synthetic Fleet {n:02d} LLC")
            session.add(cust)
            session.flush()
            session.add(
                Policy(
                    customer_id=cust.id,
                    policy_number=f"CF-{n:04d}",
                    insured_name=cust.full_name,
                    effective_date=today - timedelta(days=10),
                    expiration_date=today + timedelta(days=355),
                )
            )
        session.commit()
    finally:
        session.close()

    requested = [
        "Rebber",
        "Missing Co 1",
        "Delta",
        "Synthetic Fleet 01",
        "Synthetic Fleet 02",
        "Orphan Hauling",  # excluded without include_without_policies
        "Synthetic Fleet 03",
        "Rebber DBA 05",  # matches via CustomerEntity
        "Missing Co 2",
        "Synthetic Fleet 04",
    ]
    sql_statements: list[str] = []

    def record_sql(conn, cursor, statement, parameters, context, executemany):
        sql_statements.append(statement)

    event.listen(engine, "before_cursor_execute", record_sql)
    try:
        outcome = run(world, "customer_search", {"queries": requested})
    finally:
        event.remove(engine, "before_cursor_execute", record_sql)

    assert outcome.status == "ok", outcome.envelope
    data = outcome.envelope["data"]
    assert (data["requested"], data["returned"], data["found"], data["not_found"]) == (10, 10, 7, 3)
    assert data["omitted"] == 0 and outcome.envelope["has_more"] is False
    assert [row["query"] for row in data["results"]] == requested

    customer_selects = [s for s in sql_statements if "FROM customers" in s]
    assert len(customer_selects) == 1

    by_query = {row["query"]: row for row in data["results"]}
    assert by_query["Rebber"]["customers"][0]["full_name"] == "Rebber United Group LLC"
    assert by_query["Rebber DBA 05"]["customers"][0]["full_name"] == "Rebber United Group LLC"
    assert by_query["Orphan Hauling"]["status"] == "not_found"
    assert by_query["Missing Co 1"]["status"] == "not_found"

    # include_without_policies=True finds orphan + literal % match in list mode too.
    with_orphans = run(
        world,
        "customer_search",
        {"queries": ["Orphan Hauling", "100%"], "include_without_policies": True},
    )
    assert with_orphans.status == "ok"
    assert [r["status"] for r in with_orphans.envelope["data"]["results"]] == ["found", "found"]


def test_customer_search_list_caps_oversized_results_within_byte_limit(world):
    import json

    engine, _, _, _ = world
    today = business_time.today()
    requested: list[str] = []
    session = get_session(engine)
    try:
        for n in range(1, 31):
            code = f"BIGC{n:03d}"
            requested.append(code)
            for copy in range(4):
                cust = Customer(
                    full_name=f"{code}-{copy} Very Long Logistics Corporation " + ("Freight " * 15)
                )
                session.add(cust)
                session.flush()
                session.add(
                    Policy(
                        customer_id=cust.id,
                        policy_number=f"{code}-P{copy}",
                        insured_name=cust.full_name,
                        effective_date=today - timedelta(days=10),
                        expiration_date=today + timedelta(days=355),
                    )
                )
        session.commit()
    finally:
        session.close()

    outcome = run(world, "customer_search", {"queries": requested})
    assert outcome.status == "ok", outcome.envelope
    data = outcome.envelope["data"]
    assert data["requested"] == 30
    assert data["omitted"] > 0
    assert data["returned"] + data["omitted"] == 30
    assert outcome.envelope["has_more"] is True
    assert outcome.envelope["next_page"] is None
    assert len(json.dumps(outcome.envelope, ensure_ascii=False).encode("utf-8")) <= 16_384
    kept_ids = {c["customer_id"] for row in data["results"] for c in row["customers"]}
    assert {ev["id"] for ev in outcome.envelope["evidence"]} == kept_ids


@pytest.mark.parametrize(
    "args",
    [
        {},
        {"query": "Rebber", "queries": ["Rebber"]},
        {"queries": ["Rebber"], "page": 2},
        {"queries": []},
        {"queries": [f"Cust{n:02d}" for n in range(31)]},
        {"queries": ["Rebber", "   "]},
        {"queries": ["A" * 201]},
        {"queries": [12345]},
    ],
)
def test_customer_search_list_validation_rejects_bad_inputs(world, args):
    outcome = run(world, "customer_search", args)
    assert outcome.status == "invalid_arguments", outcome.envelope


def test_policy_search_list_agent_turn_finishes_twelve_items_within_request_limit(
    tmp_path, monkeypatch
):
    import asyncio
    import json

    from pydantic_ai.models.function import DeltaToolCall, FunctionModel

    from core.agent_models import AgentRun
    from core.application.agent.store import TurnCommand
    from core.application.artifact_storage import InMemoryArtifactStore
    from core.platform.runtime import AppRuntime
    from core.platform.unit_of_work import UnitOfWork
    from integrations.agent.pydantic_runtime import PydanticAIRuntime

    monkeypatch.setenv("AGENT_ENABLED", "true")
    monkeypatch.setenv("AGENT_MODEL", "fake-model")
    engine = make_engine(tmp_path)
    ids = seed_policies(engine)
    today = business_time.today()
    session = get_session(engine)
    try:
        for n in range(1, 10):
            session.add(
                Policy(
                    customer_id=ids["delta"],
                    policy_number=f"BULK-100{n}",
                    insured_name=f"Bulk Carrier {n} LLC",
                    carrier_name="Northland",
                    policy_type="commercial_auto",
                    effective_date=today - timedelta(days=15),
                    expiration_date=today + timedelta(days=350),
                )
            )
        session.commit()
    finally:
        session.close()

    wanted = [
        "9300217157",
        "CG-7713",
        *(f"BULK-100{n}" for n in range(1, 9)),
        "BULK-MISSING-1",
        "BULK-MISSING-2",
    ]
    assert len(wanted) == 12
    context = context_for(add_user(engine))
    runtime = AppRuntime(engine=engine, artifact_store=InMemoryArtifactStore())

    async def stream(messages, info):
        returned = [p for m in messages for p in m.parts if p.part_kind == "tool-return"]
        if not returned:
            yield {
                0: DeltaToolCall(
                    name="policy_search",
                    json_args=json.dumps({"queries": wanted}),
                )
            }
            return
        data = returned[-1].content["data"]
        lines = [
            f"- {row['query']}: {row['policies'][0]['carrier_name']}"
            if row["policies"]
            else f"- {row['query']}: not found"
            for row in data["results"]
        ]
        yield "\n".join(lines)

    runtime.agent.runtime_factory = lambda s: PydanticAIRuntime(
        FunctionModel(stream_function=stream)
    )
    service = runtime.agent.service(context, web_session_id=None)
    agent_session = asyncio.run(service.create_session())
    command = TurnCommand(
        message="Check these 12 policies: " + ", ".join(wanted),
        expected_version=1,
        idempotency_key="q" * 20,
    )

    async def turn():
        admission = await service.admit(agent_session["id"], command)
        events = [event async for event in service.stream(admission, command)]
        return admission, events

    admission, events = asyncio.run(turn())
    tool_starts = [e for e in events if e["type"] == "tool.started"]
    assert len(tool_starts) == 1
    assert events[-1]["type"] == "run.completed"
    text = events[-1]["text"]
    assert "9300217157: Progressive" in text
    assert "BULK-1008: Northland" in text
    assert "BULK-MISSING-2: not found" in text
    with UnitOfWork(engine) as uow:
        run_row = uow.session.get(AgentRun, admission.run_id)
        assert run_row.status == "completed"
        assert run_row.model_requests == 2
        assert run_row.model_requests <= 8
