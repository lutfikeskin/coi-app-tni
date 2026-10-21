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
