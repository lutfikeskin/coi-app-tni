"""Proving tests for oversized tool results shrinking to fit (findings F12-F14, F17-F18).

All fixtures are synthetic (no live providers, no real policy/customer data).
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from core import business_time
from core.application.agent.executor import ToolExecutor
from core.application.agent.features import bitrix as bitrix_feature
from core.application.agent.features import business as business_feature
from core.application.agent.features import coi as coi_feature
from core.application.agent.features import customer as customer_feature
from core.application.agent.features import policy as policy_feature
from core.application.agent.registry import build_default_registry
from core.application.agent.sizing import envelope_bytes
from core.application.artifact_storage import InMemoryArtifactStore
from core.application.bitrix_bot.dispatcher import CARD_LONG_VALUE_CHARS, card_grid
from core.database import (
    AdditionalInterest,
    CoiHolder,
    Coverage,
    Customer,
    Driver,
    Policy,
    PolicyMaster,
    PolicyRelationship,
    PolicyTerm,
    Vehicle,
    get_session,
)
from core.platform.runtime import AppRuntime
from core.platform.unit_of_work import UnitOfWork
from integrations.bitrix.client import (
    CURRENT_POLICY_NUMBER_FIELD,
    NEW_POLICY_NUMBER_FIELD,
    BitrixClient,
)
from tests.agent_support import add_user, context_for, make_engine, seed_policies
from tests.test_agent_bitrix import DESCRIPTION, RESULT, SUBJECT, WEBHOOK, FakeBitrix
from tests.test_policy_history_query import _make_revision


def _envelope_size(envelope: dict) -> int:
    return len(json.dumps(envelope, ensure_ascii=False).encode("utf-8"))


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_ENABLED", "true")
    monkeypatch.setenv("AGENT_MODEL", "fake-model")
    engine = make_engine(tmp_path)
    ids = seed_policies(engine)
    user_id = add_user(engine)
    runtime = AppRuntime(engine=engine, artifact_store=InMemoryArtifactStore())
    registry = build_default_registry()
    executor = ToolExecutor(registry, lambda: UnitOfWork(engine), runtime)
    return engine, ids, context_for(user_id), runtime, registry, executor


def _run(world, name: str, args: dict):
    _, _, context, _, _, executor = world
    return executor.execute(name, args, context=context, allowed={name})


def _attach_fake_bitrix(world) -> FakeBitrix:
    bitrix_feature.clear_option_cache()
    portal = FakeBitrix()
    runtime = world[3]
    runtime.agent.crm_client = lambda: BitrixClient(
        WEBHOOK, http_session=portal, min_interval=0, retry_delays=(), sleep=lambda _: None
    )
    return portal


def test_result_limit_constants_match_registered_tool_specs():
    registry = build_default_registry()
    expected = {
        "policies_expiring": business_feature._EXPIRING_RESULT_LIMIT,
        "customer_get": customer_feature._CUSTOMER_GET_RESULT_LIMIT,
        "policy_get": policy_feature._POLICY_RESULT_LIMIT,
        "policy_history": policy_feature._POLICY_RESULT_LIMIT,
        "policy_compare": policy_feature._POLICY_RESULT_LIMIT,
        "coi_job_list": coi_feature._COI_RESULT_LIMIT,
        "coi_prepare": coi_feature._COI_RESULT_LIMIT,
        "crm_service_requests": bitrix_feature.SERVICE_REQUESTS_RESULT_LIMIT,
        "crm_deal_list": bitrix_feature.DEAL_LIST_RESULT_LIMIT,
    }
    for name, constant in expected.items():
        spec = registry.get(name)
        assert spec is not None
        assert spec.result_byte_limit == constant, name


# -- F12: crm_service_requests ------------------------------------------------


def test_f12_crm_service_requests_cyrillic_limit_20_fits_with_omitted_count(world):
    portal = _attach_fake_bitrix(world)
    cyrillic_desc = "Просим срочно обновить сертификат страхования и добавить водителя. " * 6
    cyrillic_result = "Документы направлены клиенту и брокеру по электронной почте сегодня. " * 6
    cyrillic_title = "Грузовые перевозки Северный Альянс Логистика Общество " * 3
    portal.extra_deals = [
        {
            "id": 80000 + i,
            "categoryId": 6,
            "title": f"{cyrillic_title} #{i}",
            "stageId": "C6:EXECUTING",
            "assignedById": 7,
            "contactIds": [31],
            NEW_POLICY_NUMBER_FIELD: f"SYN-SRV-{i:04d}",
            SUBJECT: 1,
            DESCRIPTION: cyrillic_desc,
            RESULT: cyrillic_result,
            "createdTime": f"2026-10-{(i % 28) + 1:02d}T10:00:00",
            "updatedTime": f"2026-10-{(i % 28) + 1:02d}T11:00:00",
        }
        for i in range(20)
    ]

    outcome = _run(world, "crm_service_requests", {"status": "open", "limit": 20})
    assert outcome.status == "ok", outcome.envelope
    assert _envelope_size(outcome.envelope) <= bitrix_feature.SERVICE_REQUESTS_RESULT_LIMIT
    data = outcome.envelope["data"]
    assert 0 < data["returned"] < 20
    assert data["returned"] == len(data["requests"])
    assert data["omitted"] == 20 - data["returned"]
    assert outcome.envelope["has_more"] is True
    assert any(
        f"{data['omitted']} of 20 requests" in note for note in outcome.envelope["limitations"]
    )
    # Kept requests preserve newest-first order and matching evidence only.
    kept_ids = [r["request_id"] for r in data["requests"]]
    ev_req_ids = [
        ev["id"] for ev in outcome.envelope["evidence"] if ev["kind"] == "crm_service_request"
    ]
    assert ev_req_ids == kept_ids


def test_f12_crm_service_requests_small_input_unchanged(world):
    _attach_fake_bitrix(world)
    outcome = _run(world, "crm_service_requests", {"status": "open", "limit": 5})
    assert outcome.status == "ok"
    data = outcome.envelope["data"]
    assert "omitted" not in data
    assert data["returned"] == len(data["requests"]) == 1
    assert not any("left out to fit" in note for note in outcome.envelope["limitations"])


# -- F13: crm_deal_list -------------------------------------------------------


def test_f13_crm_deal_list_long_legacy_policy_numbers_fits_with_omitted_count(world):
    portal = _attach_fake_bitrix(world)
    long_new = ", ".join(f"SYN-CA-2026-{n:05d}" for n in range(25))
    long_cur = ", ".join(f"SYN-OLD-2025-{n:05d}" for n in range(25))
    portal.extra_deals = [
        {
            "id": 200000 + i,
            "categoryId": 0,
            "title": f"Synthetic Freight Carrier Group Holdings LLC Deal #{i:03d}",
            "stageId": "WON",
            "assignedById": 7,
            "ufCrm_1671636465": 9,
            NEW_POLICY_NUMBER_FIELD: long_new,
            CURRENT_POLICY_NUMBER_FIELD: long_cur,
            "ufCrm_1676991837071": "24500|USD",
            "ufCrm_1666791619566": "2026-12-31",
            "ufCrm_1670578847414": 44,
            "createdTime": "2026-09-01T10:00:00",
            "updatedTime": "2026-10-01T10:00:00",
        }
        for i in range(25)
    ]

    outcome = _run(world, "crm_deal_list", {"stage": "Sold", "limit": 25})
    assert outcome.status == "ok", outcome.envelope
    assert _envelope_size(outcome.envelope) <= bitrix_feature.DEAL_LIST_RESULT_LIMIT
    data = outcome.envelope["data"]
    assert 0 < data["returned"] < 25
    assert data["returned"] == len(data["deals"])
    assert data["omitted"] == 25 - data["returned"]
    assert outcome.envelope["has_more"] is True
    assert any(f"{data['omitted']} of 25 deals" in note for note in outcome.envelope["limitations"])
    assert [ev["id"] for ev in outcome.envelope["evidence"]] == [
        d["deal_id"] for d in data["deals"]
    ]


def test_f13_crm_deal_list_small_input_unchanged(world):
    _attach_fake_bitrix(world)
    outcome = _run(world, "crm_deal_list", {"stage": "Sold", "limit": 5})
    assert outcome.status == "ok"
    data = outcome.envelope["data"]
    assert "omitted" not in data
    assert data["returned"] == 1
    assert not any("left out to fit" in note for note in outcome.envelope["limitations"])


# -- F14: policies_expiring & customer_get ------------------------------------


def test_f14_policies_expiring_limit_40_fits_with_omitted_count(world):
    engine, ids, _, _, _, _ = world
    today = business_time.today()
    session = get_session(engine)
    try:
        for i in range(40):
            session.add(
                Policy(
                    customer_id=ids["rebber"],
                    policy_number=f"SYN-EXP-2026-{i:04d}-COMMERCIAL",
                    insured_name=f"Synthetic Interstate Freight Transport Group {i:02d} LLC",
                    business_name=f"Synthetic Interstate Logistics Operations {i:02d} Inc",
                    carrier_name="Progressive Commercial Specialty Insurance Company",
                    policy_type="commercial_auto",
                    status="active",
                    effective_date=today - timedelta(days=340),
                    expiration_date=today + timedelta(days=(i % 25) + 1),
                    bitrix_responsible_agent_name="Synthetic Agent Representative",
                )
            )
        session.commit()
    finally:
        session.close()

    outcome = _run(world, "policies_expiring", {"days": 30, "limit": 40})
    assert outcome.status == "ok", outcome.envelope
    assert _envelope_size(outcome.envelope) <= business_feature._EXPIRING_RESULT_LIMIT
    data = outcome.envelope["data"]
    assert 0 < data["returned"] < 40
    assert data["returned"] == len(data["policies"])
    assert data["omitted"] == 40 - data["returned"]
    assert outcome.envelope["has_more"] is True
    assert any(
        f"{data['omitted']} of 40 policies" in note for note in outcome.envelope["limitations"]
    )
    assert len(outcome.envelope["evidence"]) == data["returned"]
    # Soonest expiring kept first.
    days = [p["days_until_expiration"] for p in data["policies"]]
    assert days == sorted(days)


def test_f14_policies_expiring_small_input_unchanged(world):
    outcome = _run(world, "policies_expiring", {"days": 30})
    assert outcome.status == "ok"
    data = outcome.envelope["data"]
    assert "omitted" not in data and "returned" not in data
    assert len(data["policies"]) == 1


def test_f14_customer_get_limit_40_fits_with_omitted_count(world):
    engine, ids, _, _, _, _ = world
    today = business_time.today()
    session = get_session(engine)
    try:
        customer = session.get(Customer, ids["rebber"])
        assert customer is not None
        for i in range(40):
            session.add(
                Policy(
                    customer_id=customer.id,
                    policy_number=f"SYN-CUST-2026-{i:04d}-FLEET",
                    insured_name=f"Synthetic Interstate Freight Carrier Division {i:02d} LLC",
                    carrier_name="Progressive Commercial Specialty Insurance Company",
                    policy_type="commercial_auto",
                    status="active",
                    effective_date=today - timedelta(days=100),
                    expiration_date=today + timedelta(days=265),
                    premium="$24,500.00",
                )
            )
        session.commit()
    finally:
        session.close()

    outcome = _run(world, "customer_get", {"customer_id": ids["rebber"], "limit": 40})
    assert outcome.status == "ok", outcome.envelope
    assert _envelope_size(outcome.envelope) <= customer_feature._CUSTOMER_GET_RESULT_LIMIT
    policies_data = outcome.envelope["data"]["policies"]
    assert 0 < policies_data["returned"] < 40
    assert policies_data["returned"] == len(policies_data["items"])
    assert policies_data["omitted"] == 40 - policies_data["returned"]
    assert outcome.envelope["has_more"] is True
    assert any(
        f"{policies_data['omitted']} of 40 policies" in note
        for note in outcome.envelope["limitations"]
    )
    policy_evidence = [e for e in outcome.envelope["evidence"] if e["kind"] == "policy"]
    assert len(policy_evidence) == policies_data["returned"]


def test_f14_customer_get_small_input_unchanged(world):
    _, ids, _, _, _, _ = world
    outcome = _run(world, "customer_get", {"customer_id": ids["rebber"]})
    assert outcome.status == "ok"
    policies_data = outcome.envelope["data"]["policies"]
    assert "omitted" not in policies_data and "returned" not in policies_data
    assert len(policies_data["items"]) == 2


# -- F17: policy_compare, policy_history, policy_get --------------------------


def test_f17_policy_compare_large_fleet_returns_bounded_summary_with_counts(world):
    engine, ids, _, _, _, _ = world
    session = get_session(engine)
    try:
        session.add(
            PolicyRelationship(
                policy_id=ids["auto"],
                related_policy_id=ids["other"],
                relationship_type="renewal",
                confidence="confirmed",
            )
        )
        for i in range(60):
            old_vin = f"1SYNOLDTRUCK{i:05d}"
            new_vin = f"1SYNNEWTRUCK{i:05d}"
            old_v = Vehicle(
                policy_id=ids["other"],
                year=2020,
                make="Freightliner",
                model="Cascadia",
                vin=old_vin,
            )
            new_v = Vehicle(
                policy_id=ids["auto"],
                year=2024,
                make="Freightliner",
                model="Cascadia",
                vin=new_vin,
            )
            session.add_all([old_v, new_v])
            session.flush()
            for cov_name in (
                "Auto Liability",
                "Physical Damage Comprehensive",
                "Physical Damage Collision",
                "Motor Truck Cargo",
            ):
                session.add(
                    Coverage(
                        policy_id=ids["other"],
                        vehicle_id=old_v.id,
                        type=cov_name,
                        combined_single_limit=1_000_000,
                        deductible=2_500,
                    )
                )
                session.add(
                    Coverage(
                        policy_id=ids["auto"],
                        vehicle_id=new_v.id,
                        type=cov_name,
                        combined_single_limit=1_000_000,
                        deductible=1_000,
                    )
                )
        session.commit()
    finally:
        session.close()

    outcome = _run(world, "policy_compare", {"policy_id": ids["auto"]})
    assert outcome.status == "ok", outcome.envelope
    assert _envelope_size(outcome.envelope) <= policy_feature._POLICY_RESULT_LIMIT
    data = outcome.envelope["data"]
    assert data["counts"]["vehicles_added"] >= 60
    assert data["counts"]["vehicles_removed"] >= 60
    assert data["counts"]["coverage_changes"]["total"] >= 480
    assert data["omitted_total"] > 0
    assert data["omitted"]["coverage_changes"] > 0
    assert outcome.envelope["has_more"] is True
    assert any("policy_get" in note for note in outcome.envelope["limitations"])


def test_f17_policy_compare_small_diff_unchanged(world):
    engine, ids, _, _, _, _ = world
    session = get_session(engine)
    try:
        session.add(
            PolicyRelationship(
                policy_id=ids["auto"],
                related_policy_id=ids["other"],
                relationship_type="renewal",
                confidence="confirmed",
            )
        )
        session.commit()
    finally:
        session.close()
    outcome = _run(world, "policy_compare", {"policy_id": ids["auto"]})
    assert outcome.status == "ok"
    data = outcome.envelope["data"]
    assert "counts" not in data and "omitted" not in data and "omitted_total" not in data
    assert outcome.envelope["has_more"] is False


def test_f17_policy_history_large_fleet_revision_summarizes_collections(world):
    engine, ids, _, _, _, _ = world
    session = get_session(engine)
    try:
        master = PolicyMaster(
            tenant_id=1,
            policy_number_raw="9300217157",
            policy_number_normalized="9300217157",
            lob_code="ca",
        )
        session.add(master)
        session.flush()
        term = PolicyTerm(tenant_id=1, policy_master_id=master.id, term_sequence=1)
        session.add(term)
        session.flush()
        policy = session.get(Policy, ids["auto"])
        assert policy is not None
        policy.policy_term_id, policy.policy_master_id = term.id, master.id

        fleet_before = [
            {
                "year": 2022,
                "make": "Freightliner",
                "model": "Cascadia Evolution Sleeper Cab",
                "vin": f"1SYNFLEET000{i:05d}",
                "vehicle_type": "Heavy Commercial Tractor",
                "gvw": 80000,
                "chassis": "Tandem Axle Long Wheelbase",
                "body": "Conventional Sleeper",
            }
            for i in range(55)
        ]
        # Keep 53 unchanged, modify 1 (same VIN), remove 1, add 20 new trucks.
        fleet_after = list(fleet_before[:53])
        fleet_after.append({**fleet_before[53], "gvw": 82000})
        for j in range(20):
            fleet_after.append(
                {
                    "year": 2025,
                    "make": "Volvo",
                    "model": "VNL 860 Globetrotter",
                    "vin": f"4V4SYNNEW000{j:05d}",
                    "vehicle_type": "Heavy Commercial Tractor",
                    "gvw": 80000,
                    "chassis": "Tandem Axle Long Wheelbase",
                    "body": "High Roof Sleeper",
                }
            )
        rev1 = _make_revision(session, term, 1, {"vehicles": fleet_before}, None, "issuance", ["$"])
        _make_revision(
            session, term, 2, {"vehicles": fleet_after}, rev1.id, "endorsement", ["vehicles"]
        )
        session.commit()
    finally:
        session.close()

    outcome = _run(world, "policy_history", {"policy_id": ids["auto"], "limit": 2})
    assert outcome.status == "ok", outcome.envelope
    assert _envelope_size(outcome.envelope) <= policy_feature._POLICY_RESULT_LIMIT
    data = outcome.envelope["data"]
    assert data["summarized"] is True
    # Full raw VINs must never leak in the summarized diff either.
    assert "1SYNFLEET00000000" not in json.dumps(outcome.envelope)
    assert "4V4SYNNEW00000000" not in json.dumps(outcome.envelope)
    veh_change = next(c for e in data["entries"] for c in e["changes"] if c["field"] == "vehicles")
    summary = veh_change["summary"]
    assert summary["before_count"] == 55
    assert summary["after_count"] == 74
    assert summary["unchanged_count"] == 53
    assert summary["changed_count"] == 1
    assert summary["removed_count"] == 1
    assert summary["added_count"] == 20
    assert summary["added_omitted"] == 10
    assert data["omitted_change_items"] == 10


def test_f17_policy_history_many_dense_revisions_trims_trailing_entries(world):
    engine, ids, _, _, _, _ = world
    session = get_session(engine)
    try:
        master = PolicyMaster(
            tenant_id=1,
            policy_number_raw="9300217157",
            policy_number_normalized="9300217157",
            lob_code="ca",
        )
        session.add(master)
        session.flush()
        term = PolicyTerm(tenant_id=1, policy_master_id=master.id, term_sequence=1)
        session.add(term)
        session.flush()
        policy = session.get(Policy, ids["auto"])
        assert policy is not None
        policy.policy_term_id, policy.policy_master_id = term.id, master.id

        prev_id = None
        fleet: list[dict] = []
        for rev_num in range(1, 25):
            # Each revision adds 5 new vehicles and updates carrier + insured name so entries are dense.
            for k in range(5):
                fleet.append(
                    {
                        "year": 2024,
                        "make": "Freightliner Commercial",
                        "model": "Cascadia Evolution High Roof Sleeper",
                        "vin": f"1SYNREV{rev_num:02d}TRK{k:06d}",
                        "vehicle_type": "Heavy Commercial Tractor",
                        "gvw": 80000,
                        "chassis": "Tandem Axle Long Wheelbase",
                        "body": "High Roof Sleeper",
                    }
                )
            rev = _make_revision(
                session,
                term,
                rev_num,
                {
                    "identity": {"carrier_name": f"Synthetic Carrier Group Revision {rev_num:02d}"},
                    "named_insured": {
                        "insured_name": f"Synthetic Interstate Trucking Company Revision {rev_num:02d} LLC"
                    },
                    "vehicles": list(fleet),
                },
                prev_id,
                "issuance" if rev_num == 1 else "endorsement",
                ["$"]
                if rev_num == 1
                else ["identity.carrier_name", "named_insured.insured_name", "vehicles"],
            )
            prev_id = rev.id
        session.commit()
    finally:
        session.close()

    outcome = _run(world, "policy_history", {"policy_id": ids["auto"], "limit": 24})
    assert outcome.status == "ok", outcome.envelope
    assert _envelope_size(outcome.envelope) <= policy_feature._POLICY_RESULT_LIMIT
    data = outcome.envelope["data"]
    assert data["summarized"] is True
    assert 0 < data["returned"] < 24
    assert data["omitted"] == 24 - data["returned"]
    assert outcome.envelope["has_more"] is True
    assert any(
        f"{data['omitted']} of 24 history entries" in note
        for note in outcome.envelope["limitations"]
    )


def test_f17_policy_get_all_sections_limit_40_fits_with_section_omitted_counts(world):
    engine, ids, _, _, _, _ = world
    session = get_session(engine)
    try:
        for i in range(40):
            vin = f"1SYNGETFLEET{i:05d}"
            veh = Vehicle(
                policy_id=ids["auto"],
                year=2023,
                make="Freightliner",
                model="Cascadia Sleeper",
                vin=vin,
                vehicle_type="Heavy Tractor",
                gvw="80,000 lbs",
            )
            session.add(veh)
            session.flush()
            session.add(
                Coverage(
                    policy_id=ids["auto"],
                    vehicle_id=veh.id,
                    type=f"Commercial Coverage Line {i:02d}",
                    combined_single_limit=1_000_000,
                    deductible=2_500,
                    limit_descriptor=f"Scheduled commercial auto coverage endorsement line {i:02d}",
                )
            )
            session.add(
                Driver(
                    policy_id=ids["auto"],
                    full_name=f"Synthetic Commercial Driver {i:02d}",
                    is_excluded=False,
                )
            )
            session.add(
                AdditionalInterest(
                    policy_id=ids["auto"],
                    name=f"Synthetic Broker Logistics Certificate Holder {i:02d} LLC",
                    interest_type="Additional Insured",
                    address=f"{100 + i} Industrial Parkway Suite 400, Dallas, TX 75201",
                )
            )
        session.commit()
    finally:
        session.close()

    outcome = _run(
        world,
        "policy_get",
        {
            "policy_id": ids["auto"],
            "sections": [
                "summary",
                "coverages",
                "vehicles",
                "drivers",
                "additional_interests",
                "contacts",
            ],
            "limit": 40,
        },
    )
    assert outcome.status == "ok", outcome.envelope
    assert _envelope_size(outcome.envelope) <= policy_feature._POLICY_RESULT_LIMIT
    data = outcome.envelope["data"]
    assert data["omitted"]
    assert sum(data["omitted"].values()) > 0
    assert outcome.envelope["has_more"] is True
    for section, om_count in data["omitted"].items():
        assert data[section]["omitted"] == om_count
        assert data[section]["returned"] == len(data[section]["items"])
        assert data[section]["has_more"] is True
    assert any("fewer sections" in note for note in outcome.envelope["limitations"])


# -- F18: coi_job_list & coi_prepare ------------------------------------------


def test_f18_coi_job_list_bulk_jobs_preview_holders_and_fit(world, monkeypatch):
    _, ids, _, runtime, _, _ = world
    now = datetime.utcnow()
    bulk_jobs = [
        SimpleNamespace(
            job_uuid=f"00000000-0000-0000-0000-{i:012d}",
            created_at=now - timedelta(minutes=i),
            status="succeeded",
            job_type="coi.generate_bulk_zip",
            policy_id=ids["auto"],
            policy_number="9300217157",
            insured_name="Rebber United Group LLC",
            holder_names=tuple(
                f"Synthetic Freight Broker Logistics Company {i:02d}-{h:02d} LLC" for h in range(50)
            ),
            coi_type="Additional Insured",
            artifact_ready=True,
        )
        for i in range(10)
    ]

    class FakeComposition:
        def list_history(self, *, limit: int = 50):
            return bulk_jobs[:limit]

    monkeypatch.setattr(runtime, "coi_composition", lambda session, actor=None: FakeComposition())

    outcome = _run(world, "coi_job_list", {"limit": 10})
    assert outcome.status == "ok", outcome.envelope
    assert _envelope_size(outcome.envelope) <= coi_feature._COI_RESULT_LIMIT
    data = outcome.envelope["data"]
    assert data["returned"] == 10
    for job in data["jobs"]:
        assert len(job["holders"]) == 5
        assert job["holders_total"] == 50
        assert job["holders_omitted"] == 45
    assert any("holders_total" in note for note in outcome.envelope["limitations"])

    # When filtering by holder, the matched holder is prioritized into the 5-holder preview.
    filtered = _run(world, "coi_job_list", {"holder": "03-49", "limit": 10})
    assert filtered.status == "ok"
    assert filtered.envelope["data"]["returned"] == 1
    assert any("03-49" in h for h in filtered.envelope["data"]["jobs"][0]["holders"])


def test_f18_coi_job_list_25_large_bulk_jobs_trims_jobs_if_still_over_limit(world, monkeypatch):
    _, ids, _, runtime, _, _ = world
    now = datetime.utcnow()
    huge_holder = "Synthetic Ultra Long Freight Forwarding Logistics Brokerage Holdings Corp " * 3
    bulk_jobs = [
        SimpleNamespace(
            job_uuid=f"11111111-1111-1111-1111-{i:012d}",
            created_at=now - timedelta(minutes=i),
            status="succeeded",
            job_type="coi.generate_bulk_zip",
            policy_id=ids["auto"],
            policy_number="9300217157",
            insured_name="Rebber United Group LLC",
            holder_names=tuple(f"{huge_holder} {i}-{h}" for h in range(20)),
            coi_type="Additional Insured",
            artifact_ready=True,
        )
        for i in range(25)
    ]

    class FakeComposition:
        def list_history(self, *, limit: int = 50):
            return bulk_jobs[:limit]

    monkeypatch.setattr(runtime, "coi_composition", lambda session, actor=None: FakeComposition())
    outcome = _run(world, "coi_job_list", {"limit": 25})
    assert outcome.status == "ok", outcome.envelope
    assert _envelope_size(outcome.envelope) <= coi_feature._COI_RESULT_LIMIT
    data = outcome.envelope["data"]
    assert 0 < data["returned"] < 25
    assert data["omitted"] == 25 - data["returned"]
    assert outcome.envelope["has_more"] is True


def test_f18_coi_prepare_large_fleet_fits_and_card_vehicles_not_clipped(world):
    engine, ids, _, _, _, _ = world
    session = get_session(engine)
    try:
        session.add(
            CoiHolder(
                tenant_id=1,
                name="SYNTHETIC BROKER LLC",
                name_key="synthetic broker llc",
                address="100 Main St",
                city="Dallas",
                state="TX",
                zip="75201",
                email="",
            )
        )
        added_vids = []
        for i in range(80):
            v = Vehicle(
                policy_id=ids["auto"],
                year=2023,
                make="Freightliner Commercial",
                model="Cascadia Evolution High Roof Sleeper",
                vin=f"1SYNCOIFLEET{i:05d}",
            )
            session.add(v)
            session.flush()
            added_vids.append(int(v.id))
        session.commit()
    finally:
        session.close()

    # Select 60 vehicles (max allowed by CoiPrepareInput) on an 81-vehicle fleet.
    selected = added_vids[:60]
    outcome = _run(
        world,
        "coi_prepare",
        {
            "policy_id": ids["auto"],
            "holder_name": "SYNTHETIC BROKER LLC",
            "vehicle_ids": selected,
        },
    )
    assert outcome.status == "ok", outcome.envelope
    assert _envelope_size(outcome.envelope) <= coi_feature._COI_RESULT_LIMIT
    assert outcome.action is not None
    # The staged payload keeps ALL 60 vehicle_ids and full description for PDF generation.
    assert outcome.action.payload["vehicle_ids"] == selected
    assert len(outcome.action.payload["description"]) > 2000

    # Confirmation card Vehicles field is marked long=True and fits Bitrix's CARD_LONG_VALUE_CHARS
    # with an explicit count instead of silently clipping at 600 chars.
    fields = {f["label"]: f for f in outcome.action.summary["fields"]}
    assert fields["Vehicles"].get("long") is True
    assert "60 selected:" in fields["Vehicles"]["value"]
    assert len(fields["Vehicles"]["value"]) <= CARD_LONG_VALUE_CHARS
    grid = {row["NAME"]: row["VALUE"] for row in card_grid(outcome.action.summary)}
    assert grid["Vehicles"] == fields["Vehicles"]["value"]

    # Data was deduplicated/trimmed with counts to fit under 16 KiB.
    data = outcome.envelope["data"]
    assert data["vehicles_total"] == 60
    assert data["vehicles_omitted"] == 55
    assert data["description_truncated"] is True

    # Medium selection (15 vehicles, >600 chars and <=1900 chars): marked long=True and unclipped.
    medium = _run(
        world,
        "coi_prepare",
        {
            "policy_id": ids["auto"],
            "holder_name": "SYNTHETIC BROKER LLC",
            "vehicle_ids": added_vids[:15],
        },
    )
    assert medium.status == "ok", medium.envelope
    assert medium.action is not None
    med_fields = {f["label"]: f for f in medium.action.summary["fields"]}
    assert med_fields["Vehicles"].get("long") is True
    assert len(med_fields["Vehicles"]["value"]) > 600
    med_grid = {row["NAME"]: row["VALUE"] for row in card_grid(medium.action.summary)}
    assert med_grid["Vehicles"] == med_fields["Vehicles"]["value"]


def test_f18_coi_prepare_all_vehicles_massive_fleet_fits_16kib(world):
    engine, ids, _, _, _, _ = world
    session = get_session(engine)
    try:
        session.add(
            CoiHolder(
                tenant_id=1,
                name="MASSIVE FLEET BROKER LLC",
                name_key="massive fleet broker llc",
                address="200 Oak Ave",
                city="Austin",
                state="TX",
                zip="78701",
                email="",
            )
        )
        for i in range(300):
            session.add(
                Vehicle(
                    policy_id=ids["auto"],
                    year=2024,
                    make="Freightliner",
                    model="Cascadia Evolution",
                    vin=f"1SYNMASSIVE0{i:05d}",
                )
            )
        session.commit()
    finally:
        session.close()

    outcome = _run(
        world,
        "coi_prepare",
        {"policy_id": ids["auto"], "holder_name": "MASSIVE FLEET BROKER LLC"},
    )
    assert outcome.status == "ok", outcome.envelope
    assert _envelope_size(outcome.envelope) <= coi_feature._COI_RESULT_LIMIT
    assert outcome.action is not None
    # Payload retains full unshortened description with all 301 vehicles for PDF generation.
    assert "1SYNMASSIVE000299" in outcome.action.payload["description"]
    assert outcome.envelope["data"]["description_truncated"] is True


def test_sizing_envelope_bytes_matches_executor_exactly(world):
    from core.application.agent.contracts import Evidence, ToolResult

    outcome = _run(world, "policies_expiring", {"days": 30})
    assert outcome.status == "ok"
    actual = _envelope_size(outcome.envelope)
    rebuilt = ToolResult(
        data=outcome.envelope["data"],
        evidence=[Evidence(e["kind"], e["id"]) for e in outcome.envelope["evidence"]],
        status=outcome.envelope["status"],
        has_more=outcome.envelope["has_more"],
        page=1,
        limitations=outcome.envelope.get("limitations", ()),
    )
    assert envelope_bytes(rebuilt, has_page=True) == actual


def test_customer_get_oversize_aliases_still_keeps_policies_after_trimming(world):
    """S2: customer_get oversize fallback trims aliases/entities and refits policies instead of dropping all."""
    from core.database import CustomerEntity

    engine, ids, _, _, _, _ = world
    today = business_time.today()
    session = get_session(engine)
    try:
        cust = session.get(Customer, ids["rebber"])
        assert cust is not None
        for i in range(20):
            session.add(
                CustomerEntity(
                    customer_id=cust.id,
                    entity_name=f"Synthetic Entity {i:02d} " + ("X" * 1200),
                    entity_type="dba",
                )
            )
        for i in range(5):
            session.add(
                Policy(
                    policy_number=f"9300-EXTRA-{i:02d}",
                    insured_name="Rebber United Group LLC",
                    carrier_name="Progressive",
                    policy_type="commercial_auto",
                    effective_date=today - timedelta(days=10),
                    expiration_date=today + timedelta(days=355),
                    status="active",
                    customer_id=cust.id,
                )
            )
        session.commit()
    finally:
        session.close()

    outcome = _run(world, "customer_get", {"customer_id": ids["rebber"], "limit": 15})
    assert outcome.status == "ok", outcome.envelope
    assert _envelope_size(outcome.envelope) <= customer_feature._CUSTOMER_GET_RESULT_LIMIT
    policies = outcome.envelope["data"]["policies"]
    assert policies["listed_total"] >= 6
    assert len(policies["items"]) > 0


def test_batch_policy_and_customer_search_fit_executor_limit(world):
    """N4: run_batch_search fits executor byte budgets closely without exceeding result_byte_limit."""
    engine, _, _, _, _, _ = world
    today = business_time.today()
    session = get_session(engine)
    try:
        for i in range(25):
            name = f"BatchFitCarrier{i:02d} Continental Logistics Transport Holdings LLC"
            cust = Customer(full_name=name)
            session.add(cust)
            session.flush()
            for j in range(4):
                session.add(
                    Policy(
                        policy_number=f"BF-{i:02d}-{j:02d}-LONGPOLICYNUMBER",
                        insured_name=name,
                        carrier_name="National Commercial Mutual Insurance Company",
                        policy_type="commercial_auto",
                        effective_date=today - timedelta(days=10),
                        expiration_date=today + timedelta(days=355),
                        status="active",
                        customer_id=cust.id,
                    )
                )
        session.commit()
    finally:
        session.close()

    queries = [f"BatchFitCarrier{i:02d}" for i in range(25)]
    pol_out = _run(world, "policy_search", {"queries": queries, "limit": 4})
    assert pol_out.status == "ok", pol_out.envelope
    assert _envelope_size(pol_out.envelope) <= 24_576

    cust_out = _run(world, "customer_search", {"queries": queries, "limit": 4})
    assert cust_out.status == "ok", cust_out.envelope
    assert _envelope_size(cust_out.envelope) <= 16_384
