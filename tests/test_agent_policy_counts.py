"""Assistant policy filters, counts and the book-of-business overview (synthetic SQLite)."""

from datetime import datetime, timedelta

import pytest

from core import business_time
from core.application.agent.executor import ToolExecutor
from core.application.agent.registry import build_default_registry
from core.database import Policy, PolicyCancellationEvent, Vehicle, get_session
from tests.agent_support import (
    add_user,
    context_for,
    make_engine,
    seed_policies,
    unit_of_work_factory,
)

TOOLS = {"policy_list", "policy_counts", "policies_expiring", "business_overview"}
VIN = "1FUJHHDR0LLLH1234"


@pytest.fixture
def world(tmp_path):
    """The shared seed plus a cargo policy, two canceled ones and recorded details.

    Active: 9300217157 (Progressive, TX, $18,430 stored), CG-7713 (Northland,
    type "cargo" as recorded on older rows), MTC-1 (Northland, motor_truck_cargo,
    policy state OK, $2,500 stored). Expired: DF-0001. Canceled: CX-9 (with a
    recorded cancellation 5 days ago) and CX-10 (status only).
    """

    engine = make_engine(tmp_path)
    ids = seed_policies(engine)
    today = business_time.today()
    session = get_session(engine)
    try:
        auto = session.get(Policy, ids["auto"])
        auto.premium_amount, auto.premium_currency = "18430.00", "USD"
        auto.insured_state_code = "tx"
        auto.bitrix_responsible_agent_name = "Ana Agent"
        auto.bitrix_sales_manager_name = "Sam Manager"
        session.get(Policy, ids["other"]).created_at = datetime(2020, 3, 1, 12, 0)
        cargo = Policy(
            policy_number="MTC-1",
            insured_name="Blue Cargo LLC",
            carrier_name="Northland",
            policy_type="motor_truck_cargo",
            state="OK",
            effective_date=today - timedelta(days=10),
            expiration_date=today + timedelta(days=355),
            premium="$2,500",
            premium_amount="2500",
            bitrix_responsible_agent_name="ana agent",
        )
        canceled = Policy(
            policy_number="CX-9",
            insured_name="Gamma Haul Inc",
            carrier_name="Progressive",
            policy_type="commercial_auto",
            effective_date=today - timedelta(days=60),
            expiration_date=today + timedelta(days=40),
            policy_status="canceled",
            premium_amount="999",
        )
        status_only = Policy(
            policy_number="CX-10",
            insured_name="Old Import LLC",
            carrier_name="Progressive",
            policy_type="commercial_auto",
            effective_date=today - timedelta(days=90),
            expiration_date=today + timedelta(days=50),
            policy_status="canceled",
        )
        session.add_all([cargo, canceled, status_only])
        session.flush()
        session.add_all(
            [
                PolicyCancellationEvent(
                    tenant_id=1,
                    policy_id=canceled.id,
                    event_type="canceled",
                    canceled_by="insured",
                    reason_code="sold_business",
                    effective_date=today - timedelta(days=5),
                    comment="Synthetic",
                    source="manual",
                    idempotency_key="cancel-cx-9",
                ),
                # Same VIN on another active policy (other case) and on an expired one.
                Vehicle(policy_id=cargo.id, vin=VIN.lower()),
                Vehicle(policy_id=ids["other"], vin=VIN),
                Vehicle(policy_id=ids["auto"], year=2019, make="Utility", vin=None),
            ]
        )
        session.commit()
        ids.update(mtc=cargo.id, cx9=canceled.id, cx10=status_only.id)
    finally:
        session.close()
    executor = ToolExecutor(build_default_registry(), unit_of_work_factory(engine))
    return ids, context_for(add_user(engine)), executor


def run(world, name, args):
    _, context, executor = world
    return executor.execute(name, args, context=context, allowed=TOOLS)


def numbers(outcome) -> list[str]:
    return [row["policy_number"] for row in outcome.envelope["data"]["policies"]]


def groups(outcome) -> dict:
    return {group["value"]: group for group in outcome.envelope["data"]["groups"]}


def test_search_text_is_not_a_type_filter(world):
    # "cargo" in free text finds the insured named "Blue Cargo LLC" ...
    assert numbers(run(world, "policy_list", {"query": "cargo"})) == ["MTC-1"]
    # ... and only the type filter counts by recorded policy type.
    data = run(world, "policy_counts", {"policy_type": "motor_truck_cargo"}).envelope["data"]
    assert data["total"] == 1
    assert data["filters_applied"] == {"policy_type": "motor_truck_cargo"}
    outcome = run(world, "policy_counts", {"policy_type": "commercial_auto", "status": "active"})
    assert outcome.envelope["data"]["total"] == 1
    assert any("recorded type" in note for note in outcome.envelope["limitations"])


def test_counts_group_by_carrier_with_usd_premium(world):
    outcome = run(world, "policy_counts", {"status": "active", "group_by": "carrier"})
    data = outcome.envelope["data"]
    assert data["total"] == 3
    assert data["premium_usd_sum"] == 20930.0
    assert data["policies_with_usd_premium"] == 2
    by_carrier = groups(outcome)
    assert list(by_carrier) == ["Northland", "Progressive"]  # largest first
    assert by_carrier["Northland"]["policies"] == 2
    assert by_carrier["Northland"]["premium_usd_sum"] == 2500.0
    assert by_carrier["Northland"]["policies_with_usd_premium"] == 1
    assert by_carrier["Progressive"]["premium_usd_sum"] == 18430.0


def test_counts_group_by_status_say_which_status_changes_are_dated(world):
    outcome = run(world, "policy_counts", {"group_by": "status"})
    assert {key: group["policies"] for key, group in groups(outcome).items()} == {
        "active": 3,
        "canceled": 2,
        "expired": 1,
    }
    assert any("cancellations recorded" in note for note in outcome.envelope["limitations"])


def test_state_uses_the_insured_address_then_the_policy_state(world):
    outcome = run(world, "policy_counts", {"status": "active", "group_by": "state"})
    assert {key: group["policies"] for key, group in groups(outcome).items()} == {
        "TX": 1,
        "OK": 1,
        "not recorded": 1,
    }
    assert numbers(run(world, "policy_list", {"state": "ok"})) == ["MTC-1"]
    assert run(world, "policy_list", {"state": "Texas"}).status == "invalid_arguments"


def test_agent_and_manager_filters_match_part_of_the_name(world):
    agent = run(world, "policy_list", {"responsible_agent": "ANA", "sort": "policy_number_asc"})
    assert numbers(agent) == ["9300217157", "MTC-1"]
    assert numbers(run(world, "policy_list", {"sales_manager": "sam"})) == ["9300217157"]
    by_agent = run(world, "policy_counts", {"group_by": "responsible_agent"})
    assert set(groups(by_agent)) == {"Ana Agent", "ana agent", "not recorded"}
    assert any("exactly as recorded" in note for note in by_agent.envelope["limitations"])


def test_customer_filter_and_list_rows_carry_the_customer_id(world):
    ids = world[0]
    outcome = run(world, "policy_list", {"customer_id": ids["rebber"]})
    assert sorted(numbers(outcome)) == ["9300217157", "CG-7713"]
    assert {row["customer_id"] for row in outcome.envelope["data"]["policies"]} == {ids["rebber"]}


def test_date_ranges_and_month_groups(world):
    today = business_time.today()
    recent = run(
        world,
        "policy_list",
        {"effective_from": (today - timedelta(days=30)).isoformat(), "effective_to": str(today)},
    )
    assert numbers(recent) == ["MTC-1"]
    window = {
        "expiration_from": str(today + timedelta(days=30)),
        "expiration_to": str(today + timedelta(days=60)),
    }
    assert sorted(numbers(run(world, "policy_list", window))) == ["CX-10", "CX-9"]
    months = run(world, "policy_counts", {"group_by": "effective_month"})
    keys = list(groups(months))
    assert keys == sorted(keys) and len(keys) >= 4  # calendar order
    assert sum(group["policies"] for group in groups(months).values()) == 6
    backwards = {"effective_from": str(today), "effective_to": str(today - timedelta(days=1))}
    assert run(world, "policy_list", backwards).status == "invalid_arguments"
    assert run(world, "policy_list", {"effective_from": "06/01/2026"}).status == (
        "invalid_arguments"
    )


def test_created_dates_are_when_the_record_was_added(world):
    old = run(world, "policy_list", {"created_from": "2020-03-01", "created_to": "2020-03-01"})
    assert numbers(old) == ["DF-0001"]
    assert any("added to this application" in note for note in old.envelope["limitations"])
    today = str(business_time.today())
    assert run(world, "policy_counts", {"created_from": today}).envelope["data"]["total"] == 5


def test_canceled_dates_use_recorded_cancellations_only(world):
    today = business_time.today()
    outcome = run(world, "policy_list", {"canceled_from": str(today - timedelta(days=30))})
    assert numbers(outcome) == ["CX-9"]  # CX-10 is canceled with no recorded date
    assert any("no cancellation date" in note for note in outcome.envelope["limitations"])
    later = run(world, "policy_counts", {"canceled_from": str(today)})
    assert later.envelope["data"]["total"] == 0


def test_canceled_dates_need_a_tenant():
    """The executor already refuses a context without a tenant; the handler does too."""

    from core.application.agent.contracts import ToolCall
    from core.application.agent.features.business import PolicyCountsInput, policy_counts
    from core.application.errors import ApplicationValidationError

    call = ToolCall(session=None, context=context_for(1, tenant_id=None), runtime=None)
    with pytest.raises(ApplicationValidationError) as raised:
        policy_counts(call, PolicyCountsInput(canceled_from="2026-01-01"))
    assert raised.value.error_code == "policy.cancellation_dates_unavailable"


def test_list_sorts_by_premium_and_effective_date(world):
    by_premium = numbers(run(world, "policy_list", {"sort": "premium_desc"}))
    assert by_premium[:3] == ["9300217157", "MTC-1", "CX-9"]
    by_effective = numbers(run(world, "policy_list", {"sort": "effective_desc"}))
    assert by_effective[:2] == ["MTC-1", "CX-9"] and by_effective[-1] == "DF-0001"
    assert numbers(run(world, "policy_list", {"sort": "created_asc"}))[0] == "DF-0001"


def test_policy_list_searches_a_masked_vin_by_its_visible_part(world):
    args = {"query": "…LH1234", "status": "active", "sort": "policy_number_asc"}
    assert numbers(run(world, "policy_list", args)) == ["9300217157", "MTC-1"]


def test_group_list_is_capped(world, monkeypatch):
    from core.application.agent.features import business

    monkeypatch.setattr(business, "_GROUP_LIMIT", 1)
    outcome = run(world, "policy_counts", {"group_by": "carrier"})
    data = outcome.envelope["data"]
    assert data["groups_total"] == 2 and len(data["groups"]) == 1
    assert any("Only the 1 largest" in note for note in outcome.envelope["limitations"])


def test_expiring_window_reaches_a_year(world):
    data = run(world, "policies_expiring", {"days": 365}).envelope["data"]
    assert [row["policy_number"] for row in data["policies"]] == ["9300217157", "CG-7713", "MTC-1"]
    assert run(world, "policies_expiring", {"days": 366}).status == "invalid_arguments"


def test_overview_breakdowns_count_active_policies_only(world):
    outcome = run(world, "business_overview", {})
    data = outcome.envelope["data"]
    policies = data["policies"]
    assert policies["total_all_statuses"] == 6
    assert policies["active"] == 3 and policies["canceled"] == 2
    assert policies["active_expiring_within_30_days"] == 1
    assert policies["active_expiring_within_60_days"] == 1  # canceled CX-9/CX-10 left out
    assert data["active_policy_types"] == {
        "commercial_auto": 1,
        "cargo": 1,
        "motor_truck_cargo": 1,
    }
    assert data["active_top_carriers"] == [
        {"carrier": "Northland", "policies": 2},
        {"carrier": "Progressive", "policies": 1},
    ]
    # One VIN on two active policies (case differs) counts once; the expired copy not at all.
    assert data["active_vehicles"] == {"distinct_vins": 1, "without_vin": 1}
    assert data["active_premium"] == {"usd_sum": 20930.0, "policies_with_usd_amount": 2}
    assert data["customers"] == {"with_an_active_policy": 1, "with_any_policy": 2}
    assert sum(data["active_expirations_by_month"].values()) == 1  # CX-9/CX-10 excluded
    limitations = " ".join(outcome.envelope["limitations"])
    assert "active policies only" in limitations
    assert "1 active policies have no usable amount" in limitations
