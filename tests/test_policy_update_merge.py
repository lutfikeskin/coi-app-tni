"""Existing-policy extraction updates keep the writer's full-state contract."""

from copy import deepcopy
from datetime import datetime

import pytest
from sqlalchemy import text

from core.application.document_issuances import record_certificate_issuance
from core.application.dto.extraction_review import ReviewCollectionOverrides
from core.application.extraction_review import build_diff_rows, resolve_review_edits
from core.application.policy_factory import prepare_extraction_candidate
from core.application.policy_persistence import PolicyPersistenceService
from core.application.policy_review import PolicyReviewService
from core.database import Policy, PolicyRevision
from tests.test_canonical_policy_writer import VALID_VIN, _full_payload

VIN_B = "1M8GDM9AXKP042788"
VIN_C = "1FTFW1E50MFC00000"
CLASSES = "general_liability.classifications"


def _fleet():
    data = _full_payload()
    data["classification"]["document_type"] = "declarations_page"
    data["vehicles"][0].update(gvw=4500, chassis="Cab", body="Box", vehicle_type="Truck")
    data["vehicles"].append({"vin": VIN_B, "year": 2021, "make": "Demo"})
    data["drivers"][0].update(license_number="D123456", is_excluded=True)
    data["drivers"].append({"full_name": "Other Driver"})
    data["coverages"].append({**data["coverages"][0], "vehicle_vin": VIN_B})
    data["additional_interests"][0].update(address=None)
    data["policy"].update(
        naic_number="12345",
        underwriter_name="Writer Underwriter",
        insured_address="1 Test St",
        insured_city="Test",
        insured_state_code="NY",
        insured_zip="10001",
        state="NY",
        business_name="Writer",
        financial_responsibility_name="Test Producer",
    )
    return data


def _seed(session, data):
    assert PolicyReviewService(session).save_reviewed(data).success
    return session.query(Policy).one()


@pytest.mark.parametrize("mode,count", [("merge", 2), ("replace_schedules", 1)])
def test_full_state_preserves_survivor_ids(mock_db_session, mode, count):
    session = mock_db_session
    policy = _seed(session, _fleet())

    def ids():
        return (
            next(v.id for v in policy.vehicles if v.vin == VALID_VIN),
            next(d.id for d in policy.drivers if d.full_name == "Dee Driver"),
            next(c.id for c in policy.coverages if c.vehicle.vin == VALID_VIN),
            policy.additional_interests[0].id,
        )

    original = ids()
    update = _full_payload()
    update["classification"]["document_type"] = "declarations_page"
    update["update_mode"] = mode
    update["drivers"][0].update(license_number=None)
    update["coverages"][0]["deductible"] = 750
    update["vehicles"][0]["year"] = 2022
    assert PolicyReviewService(session).save_reviewed(update).success
    session.expire_all()
    assert ids() == original
    assert len(policy.vehicles) == len(policy.drivers) == len(policy.coverages) == count
    assert {c.vehicle_id for c in policy.coverages} == {v.id for v in policy.vehicles}
    driver = next(d for d in policy.drivers if d.id == original[1])
    assert driver.is_excluded and driver.license_number == "D123456"
    survivor = next(v for v in policy.vehicles if v.id == original[0])
    assert (survivor.year, survivor.gvw, survivor.chassis, survivor.body) == (
        2022,
        4500,
        "Cab",
        "Box",
    )
    assert policy.additional_interests[0].address == "1 Finance Way"
    revisions = session.query(PolicyRevision).order_by(PolicyRevision.id).all()
    assert len(revisions) == 2
    assert len(revisions[0].canonical_snapshot["vehicles"]) == 2
    assert len(revisions[1].canonical_snapshot["vehicles"]) == count


def test_certificate_history_survives_other_canonical_writes(mock_db_session):
    session = mock_db_session
    session.execute(text("PRAGMA foreign_keys=ON"))
    data = _full_payload()

    def holder(name):
        return {"name": name, "interest_type": "Certificate Holder", "address": "1 Test St"}

    data["additional_interests"] = [holder("Holder A")]
    policy = _seed(session, data)
    vehicle_id, holder_id = policy.vehicles[0].id, policy.additional_interests[0].id
    issuance = record_certificate_issuance(
        session,
        policy=policy,
        holder_name="Holder A",
        holder_address="1 Test St",
        interest_type="Certificate Holder",
        additional_interest_id=holder_id,
        delivery_channel="print",
    )
    session.commit()

    def check():
        session.expire_all()
        assert issuance.additional_interest_id == holder_id
        assert issuance.additional_interest.name == "Holder A"
        assert policy.vehicles[0].id == vehicle_id

    persistence = PolicyPersistenceService(session)
    assert persistence.record_coi_generated_interest(policy, holder("Holder B"))[0]
    session.commit()
    check()
    assert persistence.apply_bitrix_premium_update(
        policy,
        None,
        {"premium": "$2,000", "premium_amount": "2000", "premium_currency": "USD"},
        datetime(2026, 2, 1),
    ).success
    session.commit()
    check()
    data["additional_interests"] = [holder("Holder C")]
    data["_duplicate_action"] = "update_existing"
    assert persistence.save_policy_from_extraction(data)[0]
    check()
    assert {i.name for i in policy.additional_interests} == {"Holder A", "Holder B", "Holder C"}
    persistence.update_additional_interest_collection(
        policy, [holder("Holder B"), holder("Holder C")], expected_version=policy.version
    )
    session.expire_all()
    assert issuance.additional_interest_id is None
    assert policy.vehicles[0].id == vehicle_id


def test_scalar_omissions_and_explicit_clears(mock_db_session):
    policy = _seed(mock_db_session, _fleet())
    data = _full_payload()
    data["policy"].update(premium=None, insured_city="Partial", carrier_name=" WRITER carrier ")
    candidate = prepare_extraction_candidate(data, policy)["policy"]
    for key in (
        "premium",
        "insured_address",
        "insured_city",
        "insured_state_code",
        "insured_zip",
        "state",
        "business_name",
        "financial_responsibility_name",
        "underwriter_name",
        "naic_number",
    ):
        assert candidate[key] == getattr(policy, key)
    data["policy"].update(
        carrier_name="Other Carrier", insured_address="2 Test St", expiration_date="2028-01-01"
    )
    changed = prepare_extraction_candidate(data, policy)["policy"]
    for key in ("premium", "insured_zip", "insured_state_code", "underwriter_name", "naic_number"):
        assert changed[key] is None
    data = _full_payload()
    cleared = resolve_review_edits(
        data, {"premium": "", "business_name": "", "naic_number": "", "insured_address": ""}
    )
    result = prepare_extraction_candidate(cleared, policy)["policy"]
    assert all(
        result[key] is None
        for key in ("premium", "business_name", "naic_number", "insured_address")
    )


@pytest.mark.parametrize("street", [None, "1 Test St"])
def test_partial_address_updates_and_review_clears(mock_db_session, street):
    data = _fleet()
    data["policy"]["insured_address"] = street
    policy = _seed(mock_db_session, data)
    update = _full_payload()

    def address(source):
        candidate = prepare_extraction_candidate(source, policy)["policy"]
        return tuple(
            candidate[key]
            for key in ("insured_address", "insured_city", "insured_state_code", "insured_zip")
        )

    assert address(update) == (street, "Test", "NY", "10001")
    update["policy"].update(insured_address=None, insured_city="New City", insured_zip=None)
    expected = (street, "Test" if street else "New City", "NY", "10001")
    assert address(update) == expected
    update["policy"]["insured_address"] = "  "
    assert address(update) == expected
    cleared = resolve_review_edits(update, {"insured_address": "", "insured_city": ""})
    assert address(cleared) == (None, None, "NY", "10001")
    update["policy"] = {**_full_payload()["policy"], "insured_address": "2 Other St"}
    assert address(update) == ("2 Other St", None, None, None)


def test_review_distinguishes_interest_enrichment_from_manual_removal(mock_db_session):
    data = _fleet()
    data["additional_interests"].append(
        {"name": "Other Holder", "interest_type": "Certificate Holder"}
    )
    _seed(mock_db_session, data)
    service = PolicyReviewService(mock_db_session)
    update = _full_payload()
    extracted = service.preview(resolve_review_edits(update))
    additions = [row for row in build_diff_rows(extracted) if row.field == "additional_interests"]
    assert [row.change_kind for row in additions] == ["added"]
    assert "1 Finance Way" in additions[0].edited_value
    assert "Other Holder" not in additions[0].edited_value
    assert not extracted.diff_preview["impact"].destructive

    manual = service.preview(
        resolve_review_edits(update, collections=ReviewCollectionOverrides(interests=[]))
    )
    removals = [row for row in build_diff_rows(manual) if row.field == "additional_interests"]
    assert [row.change_kind for row in removals] == ["removed", "removed"]
    assert {row.database_value.splitlines()[0] for row in removals} == {
        "Other Holder",
        "Bank Interest",
    }
    assert manual.diff_preview["impact"].removals == {"additional_interests": 2}


@pytest.mark.parametrize(
    "doc,code,mode,locked",
    [
        ("certificate_of_insurance", None, "merge", True),
        ("memorandum", None, "merge", True),
        ("application", "OUTPUT_TRUNCATED", "merge", True),
        ("renewal_declarations", "TRUNCATED_PACKET_REVIEW", "merge", True),
        ("declarations_page", "VERIFICATION_INCOMPLETE", "merge", False),
        ("declarations_page", "COVERAGE_SIGNAL_OMISSION", "merge", False),
        ("unknown", None, "merge", False),
        ("declarations_page", None, "replace_schedules", False),
        ("application", None, "replace_schedules", False),
        ("renewal_declarations", None, "replace_schedules", False),
    ],
)
def test_document_authority_and_empty_schedules(mock_db_session, doc, code, mode, locked):
    policy = _seed(mock_db_session, _fleet())
    data = _full_payload()
    data["classification"]["document_type"] = doc
    data["validation"] = {"findings": [{"code": code}]}
    data["drivers"] = []
    candidate = prepare_extraction_candidate(data, policy)
    assert candidate["update_mode"] == mode
    assert bool(candidate["update_lock_reason"]) == locked
    assert len(candidate["drivers"]) == 2
    assert "drivers" in " ".join(candidate["update_notices"]).lower()
    data["update_mode"] = "replace_schedules"
    forced = prepare_extraction_candidate(data, policy)
    assert len(forced["vehicles"]) == (2 if locked else 1)


def test_partial_auto_and_role_enrichment(mock_db_session):
    policy = _seed(mock_db_session, _fleet())
    data = _full_payload()
    data["classification"]["document_type"] = "declarations_page"
    data["vehicles"][0]["vin"] = VIN_C
    data["coverages"] = []
    data["drivers"] = [{"full_name": "Dee Driver", "is_excluded": False}]
    interest = data["additional_interests"][0]
    interest["interest_type"] = "Certificate Holder"
    data["additional_interests"].extend(
        [{**interest, "address": "2 Other St"}, {**interest, "interest_type": "Lienholder"}]
    )
    result = prepare_extraction_candidate(data, policy)
    assert result["update_mode"] == "merge"
    assert len(result["vehicles"]) == 3 and len(result["coverages"]) == 2
    assert not any(d["is_excluded"] for d in result["drivers"])
    data["policy"]["liability_limit"] = "1000000"
    reviewed = resolve_review_edits(data, update_mode="replace_schedules")
    full = prepare_extraction_candidate(reviewed, policy)
    assert len(full["vehicles"]) == 3
    assert {c.get("vehicle_vin") for c in full["coverages"]} >= {VALID_VIN, VIN_B}
    assert "coverages" in " ".join(full["update_notices"])
    assert {(i["address"], i["interest_type"]) for i in result["additional_interests"]} == {
        ("1 Finance Way", "Loss Payee"),
        ("2 Other St", "Certificate Holder"),
        ("1 Finance Way", "Lienholder"),
    }


def test_gl_and_driver_losses_rank_ahead_of_additions(mock_db_session):
    data = _fleet()
    classes = [
        {"class_code": "100", "description": "One", "exposure": 100},
        {"class_code": "200", "description": "Two"},
    ]
    data["product_extensions"] = {
        CLASSES: classes,
        "general_liability.coverage_trigger": "occurrence",
    }
    policy = _seed(mock_db_session, data)
    update = _full_payload()
    assert (
        prepare_extraction_candidate(update, policy)["product_extensions"]
        == data["product_extensions"]
    )
    update["classification"]["policy_type"] = "general_liability"
    update["product_data"] = {"general_liability": {"classifications": []}}
    assert prepare_extraction_candidate(update, policy)["product_extensions"][CLASSES] == classes
    update["product_data"]["general_liability"]["classifications"] = [
        {**classes[0], "exposure": 200}
    ]
    update["drivers"] = [{"full_name": f"Added {i}"} for i in range(85)]
    merged = prepare_extraction_candidate(deepcopy(update), policy)
    assert len(merged["product_extensions"][CLASSES]) == 2
    update["update_mode"] = "replace_schedules"
    preview = PolicyReviewService(mock_db_session).preview(update)
    assert any(c["field"] == "product_extensions" for c in preview.diff_preview["changes"])
    impact = preview.diff_preview["impact"]
    assert impact.removals == {"vehicles": 1, "drivers": 2, "coverages": 1, CLASSES: 1}
    assert impact.additions == 85
    rows = build_diff_rows(preview)
    assert len(rows) == 80
    assert all(row.change_kind == "removed" for row in rows[:5])
    assert sum(row.field == "drivers" for row in rows[:5]) == 2
    assert any(row.field == CLASSES for row in rows[:5])


@pytest.mark.parametrize(
    "change", ["vehicle", "driver", "coverage", "classification", "limit", "additive"]
)
def test_pass_queue_rechecks_destructive_diff_even_with_confirmation(monkeypatch, tmp_path, change):
    from fastapi.testclient import TestClient

    from core.application.artifact_storage import InMemoryArtifactStore
    from core.application.extraction_jobs import ExtractionJobService
    from core.database import init_db
    from core.platform.unit_of_work import UnitOfWork
    from tests.test_general_liability_app import _gl_extracted_payload
    from tests.test_review_gate_adversarial import (
        _create_and_execute_job,
        _pass_commercial_auto_payload,
        _seed_user,
        _settings,
    )
    from web.app import create_app
    from web.presenters.process_policies_decision import present_process_policies_decision
    from web.security.rate_limit import MemoryRateLimiter

    db = str(tmp_path / "queue.db")
    monkeypatch.setenv("SQLITE_DB_PATH", db)
    engine = init_db(db)
    store = InMemoryArtifactStore()
    actor, session = _seed_user(engine)
    monkeypatch.setattr("web.app._build_artifact_store", lambda settings: store)
    payload = _pass_commercial_auto_payload()
    payload["vehicles"] = [
        {"vin": VALID_VIN, "make": "Demo", "year": 2021},
        {"vin": VIN_B, "make": "Demo", "year": 2022},
    ]
    payload["drivers"] = [{"full_name": "First Driver"}, {"full_name": "Second Driver"}]
    if change == "classification":
        payload = _gl_extracted_payload()
        payload.update(document_type="declarations_page", extractable=True)
        payload["product_data"]["general_liability"]["classifications"].append(
            {"class_code": "12345", "description": "Second class"}
        )
    if change == "coverage":
        payload["coverages"].append(
            {"coverage_code": "COMP", "vehicle_vin": VALID_VIN, "deductible": 500}
        )
    with UnitOfWork(engine) as uow:
        _seed(uow.session, payload)
    if change == "limit":
        payload["coverages"][0]["limits"]["combined_single_limit"] = 500000
    elif change == "classification":
        payload["product_data"]["general_liability"]["classifications"].pop()
    elif change == "additive":
        payload["drivers"].append({"full_name": "New Driver"})
    else:
        payload[change + "s"].pop()
    job = _create_and_execute_job(engine, store, actor, payload, idempotency_key="queue-test")
    with UnitOfWork(engine) as uow:
        service = ExtractionJobService(uow.session, store, actor=actor)
        review = service.get_review_for_job(job)
        assert review.system_review_disposition == "PASS"
        decision = present_process_policies_decision(service.detail(job), review=review)
        assert decision.can_save_extracted == (change == "additive")
        assert decision.requires_update_confirmation == (change != "additive")
        if change == "classification":
            assert review.impact.removals == {CLASSES: 1}
        if change == "limit":
            merged = service.get_review_for_job(job, update_mode="merge")
            assert merged.diff_rows == review.diff_rows
            assert merged.reviewed_diff_token != review.reviewed_diff_token
            assert review.impact.reductions == 1
            assert review.diff_rows[0].change_kind == "reduced"
            assert "1,000,000" in review.diff_rows[0].database_value
            assert "500,000" in review.diff_rows[0].edited_value
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        path = f"/policies/process/jobs/{job}"
        page = client.get(path + "/review")
        assert ('name="confirm_existing_update"' in page.text) == (change != "additive")
        data = {
            "_csrf": session.csrf_token,
            "expected_state_token": review.review_state_token,
            "idempotency_key": "queue-save",
            "duplicate_action": "update_existing",
            "save_mode": "fast_save",
        }
        if change != "additive":
            data.update(confirm_existing_update="1", reviewed_diff_token=review.reviewed_diff_token)
        response = client.post(path + "/save", data=data, follow_redirects=False)
        if change == "additive":
            assert response.status_code == 303
        else:
            assert response.status_code in {400, 422} and "requires review" in response.text
            if change == "limit":
                stale = client.post(
                    path + "/save",
                    data={**data, "save_mode": "review", "update_mode": "merge"},
                    follow_redirects=False,
                )
                assert (
                    stale.status_code in {400, 422}
                    and "confirm the existing-policy update" in stale.text
                )
            data.pop("confirm_existing_update")
            data["save_mode"] = "review"
            response = client.post(path + "/save", data=data, follow_redirects=False)
            assert (
                response.status_code in {400, 422}
                and "confirm the existing-policy update" in response.text
            )
    with UnitOfWork(engine) as uow:
        assert uow.session.query(PolicyRevision).count() == (2 if change == "additive" else 1)


def test_deterministic_legacy_and_ambiguous_matches(mock_db_session):
    from core.application.policy_collection_sync import sync_policy_collections_from_dict
    from core.database import AdditionalInterest, Coverage, Driver, Vehicle

    session = mock_db_session
    policy = Policy(policy_number="SYNC-LEGACY", carrier_name="Demo", insured_name="Demo")
    policy.drivers = [
        Driver(full_name="One", license_number="ABC123"),
        Driver(full_name="Two", license_number="XXXX123456"),
        Driver(full_name="Three", license_number="*123456"),
        Driver(full_name="Four", license_number="1234"),
    ]
    policy.vehicles = [Vehicle(year=2020, make="Demo", vehicle_type="Trailer") for _ in range(2)]
    policy.coverages = [
        Coverage(type="Legacy", per_occurrence=1000),
        Coverage(coverage_code="COMP", deductible=100),
        Coverage(coverage_code="COMP", deductible=200),
    ]
    policy.additional_interests = [
        AdditionalInterest(name="Bank", interest_type="Lienholder", address=a)
        for a in (None, "First")
    ]
    session.add(policy)
    session.commit()
    ids = {
        k: [r.id for r in getattr(policy, k)]
        for k in ("drivers", "vehicles", "coverages", "additional_interests")
    }
    sync_policy_collections_from_dict(
        policy,
        {
            "drivers": [
                {"full_name": "Name correction", "license_number": "abc-123"},
                {"full_name": "Five", "license_number": "XXXX123456"},
                {"full_name": "Six", "license_number": "*123456"},
                {"full_name": "Seven", "license_number": "1234"},
            ],
            "vehicles": [
                {"year": 2020, "make": "demo", "type": "Trailer", "body": "First"},
                {"year": 2020, "make": "Demo", "type": "Trailer", "body": "Second"},
                {"year": 2022, "make": "Demo", "type": "Trailer"},
            ],
            "coverages": [
                {"coverage_code": "COMP", "deductible": 200},
                {"type": "Legacy", "per_occurrence": 1000},
                {"coverage_code": "COMP", "deductible": 100},
            ],
            "additional_interests": [
                {"name": "Bank", "interest_type": "Lienholder", "address": a}
                for a in ("Second", "First")
            ],
        },
        dict.fromkeys(ids, True),
        normalize_vehicles=False,
    )
    session.flush()
    assert policy.drivers[0].id == ids["drivers"][0]
    assert all(row.id not in ids["drivers"] for row in policy.drivers[1:])
    assert [row.id for row in policy.vehicles[:2]] == ids["vehicles"]
    assert policy.vehicles[2].id not in ids["vehicles"]
    assert [row.id for row in policy.coverages] == [ids["coverages"][i] for i in (2, 0, 1)]
    assert [row.id for row in policy.additional_interests] == ids["additional_interests"]
