"""Application-layer tests for standalone Commercial General Liability (CA-12 Phase 1).

Proves:
- Canonical `product_data` -> `product_extensions` bridge in `policy_factory` and
  `PolicyPersistenceService` persists cleanly into both `PolicyRevision.canonical_snapshot`
  and `Policy.extraction_extras` (zero DB migration, zero silent drops).
- `PolicyQueryService.get_policy_detail_dto()` surfaces `product_extensions`.
- Extraction review draft/save round-trip (`ExtractionJobService` + web routes)
  displays and persists GL Details edits into `product_extensions["general_liability.*"]`.
- Review & Policy Detail HTML render the **General Liability Details** card and hide
  empty Vehicles/Drivers on standalone GL (with collapsible schedules if non-empty),
  while Commercial Auto policies render normally with zero regressions.
"""

from __future__ import annotations

import json
import re
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core import business_time
from core.application.artifact_storage import InMemoryArtifactStore
from core.application.policy_factory import prepare_extraction_candidate
from core.application.policy_persistence import PolicyPersistenceService
from core.application.policy_query import PolicyQueryService
from core.application.web_sessions import WebSessionService
from core.database import (
    AppUser,
    Coverage,
    Driver,
    Policy,
    PolicyRevision,
    Vehicle,
    init_db,
)
from core.platform.unit_of_work import UnitOfWork
from tests.test_extraction_jobs import _execute_with_payload, _seed_user_and_job
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter
from web.settings import WebSettings


def _settings() -> WebSettings:
    return WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
        gemini_api_key="test-key",
    )


def _session(engine, *, role: str = "admin", email: str = "gl-tester@example.test"):
    with UnitOfWork(engine) as uow:
        user = AppUser(email=email, role=role, status="approved")
        uow.session.add(user)
        uow.session.flush()
        created = WebSessionService(uow.session).create(int(user.id))
        uow.commit()
        return created


def _state_token(html: str) -> str:
    match = re.search(r'name="expected_state_token" value="([^"]+)"', html)
    assert match, "expected expected_state_token input in HTML"
    return match.group(1)


def _gl_extracted_payload(*, include_vehicle: bool = False) -> dict:
    return {
        "classification": {
            "document_type": "declarations_page",
            "policy_type": "general_liability",
            "confidence": "high",
            "signals": ["commercial general liability declarations"],
        },
        "policy": {
            "carrier_name": "Example Mutual Insurance Company",
            "underwriter_name": "Example Mutual Casualty Co",
            "naic_number": "12345",
            "policy_number": "CGL-2026-001",
            "policy_type": "general_liability",
            "account_type": "commercial",
            "effective_date": "2026-01-01",
            "expiration_date": "2027-01-01",
            "insured_name": "Example Builders LLC",
            "business_name": "Example Builders LLC",
            "insured_address": "200 Example Ave",
            "insured_city": "Springfield",
            "insured_state_code": "IL",
            "insured_zip": "62701",
            "premium": "$1,850.00",
        },
        "coverages": [
            {
                "coverage_code": "GL_OCCURRENCE",
                "display_name": "General Liability - Per Occurrence",
                "family": "general_liability",
                "limit_structure": "per_occurrence",
                "limits": {"per_occurrence": 1_000_000},
            },
            {
                "coverage_code": "GL_AGGREGATE",
                "display_name": "General Liability - Aggregate",
                "family": "general_liability",
                "limit_structure": "aggregate",
                "limits": {"aggregate": 2_000_000},
            },
            {
                "coverage_code": "GL_PRODUCTS_COMP_OPS",
                "display_name": "Products/Completed Operations Aggregate",
                "family": "general_liability",
                "limit_structure": "aggregate",
                "limits": {"aggregate": 2_000_000},
            },
            {
                "coverage_code": "GL_PERSONAL_ADV_INJURY",
                "display_name": "Personal & Advertising Injury",
                "family": "general_liability",
                "limit_structure": "per_occurrence",
                "limits": {"per_occurrence": 1_000_000},
            },
            {
                "coverage_code": "GL_DAMAGE_RENTED_PREMISES",
                "display_name": "Damage to Rented Premises",
                "family": "general_liability",
                "limit_structure": "per_occurrence",
                "limits": {"per_occurrence": 100_000},
            },
            {
                "coverage_code": "MED_PAY",
                "display_name": "Medical Payments",
                "family": "medical_payments",
                "limit_structure": "split",
                "limits": {"per_person": 5_000},
            },
        ],
        "vehicles": (
            [
                {
                    "year": 2024,
                    "make": "Ford",
                    "model": "F-250",
                    "vin": "1FT7W2B60REC00001",
                    "vehicle_type": "Pickup",
                }
            ]
            if include_vehicle
            else []
        ),
        "drivers": [],
        "product_data": {
            "general_liability": {
                "coverage_trigger": "occurrence",
                "retroactive_date": None,
                "aggregate_applies_per": "project",
                "aggregate_applies_other_text": None,
                "deductible_or_sir_type": "deductible",
                "deductible_or_sir_amount": 1000,
                "deductible_or_sir_basis": "per_occurrence",
                "endorsements": {
                    "additional_insured_ongoing_ops": True,
                    "additional_insured_completed_ops": False,
                    "primary_and_noncontributory": True,
                    "waiver_of_subrogation": False,
                    "per_project_aggregate": True,
                    "per_location_aggregate": False,
                    "form_numbers": ["CG 20 10", "CG 20 01", "CG 25 03"],
                },
                "classifications": [
                    {
                        "class_code": "91580",
                        "description": "Contractors Executive Supervisors",
                        "premium_basis": "Payroll",
                        "exposure": "250000",
                        "location_number": "1",
                    }
                ],
            }
        },
        "validation": {
            "findings": [],
            "summary": {
                "total_count": 0,
                "severity_counts": {"ERROR": 0, "WARNING": 0},
                "reason_code_counts": {},
            },
        },
    }


def test_product_data_persists_into_canonical_snapshot_and_extraction_extras(tmp_path: Path):
    engine = init_db(f"sqlite:///{tmp_path / 'gl_persist.db'}")
    raw_payload = _gl_extracted_payload()

    candidate = prepare_extraction_candidate(raw_payload)
    ext_cand = candidate["product_extensions"]
    assert ext_cand["general_liability.coverage_trigger"] == "occurrence"
    assert ext_cand["general_liability.aggregate_applies_per"] == "project"
    assert ext_cand["general_liability.deductible_or_sir_amount"] == 1000
    assert ext_cand["general_liability.endorsements"]["additional_insured_ongoing_ops"] is True
    assert ext_cand["general_liability.classifications"][0]["class_code"] == "91580"

    with UnitOfWork(engine) as uow:
        ok, _msg = PolicyPersistenceService(uow.session).save_policy_from_extraction(
            raw_payload, commit=False
        )
        assert ok is True
        uow.commit()

    with UnitOfWork(engine) as uow:
        policy = uow.session.query(Policy).filter_by(policy_number="CGL-2026-001").one()
        policy_id = int(policy.id)
        assert policy.policy_type == "general_liability"
        extras = json.loads(policy.extraction_extras or "{}")
        ext = extras.get("product_extensions") or {}
        assert ext["general_liability.coverage_trigger"] == "occurrence"
        assert ext["general_liability.aggregate_applies_per"] == "project"
        assert ext["general_liability.endorsements"]["form_numbers"] == [
            "CG 20 10",
            "CG 20 01",
            "CG 25 03",
        ]
        assert ext["general_liability.classifications"][0]["class_code"] == "91580"

        assert policy.policy_term_id is not None
        revisions = (
            uow.session.query(PolicyRevision)
            .filter_by(policy_term_id=policy.policy_term_id)
            .order_by(PolicyRevision.revision_number.asc())
            .all()
        )
        assert len(revisions) >= 1
        snap = revisions[-1].canonical_snapshot
        assert snap["product_extensions"]["general_liability.coverage_trigger"] == "occurrence"
        assert (
            snap["product_extensions"]["general_liability.deductible_or_sir_type"] == "deductible"
        )

        detail = PolicyQueryService(uow.session).get_policy_detail_dto(policy_id)
        assert detail is not None
        assert detail.product_extensions["general_liability.aggregate_applies_per"] == "project"
        assert (
            detail.product_extensions["general_liability.classifications"][0]["class_code"]
            == "91580"
        )


def test_review_gl_details_ui_edit_round_trip_and_policy_detail_rendering(
    monkeypatch, tmp_path: Path
):
    db_path = tmp_path / "gl_review_http.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _session(engine, role="admin", email="gl-review@example.test")
    store = InMemoryArtifactStore()
    monkeypatch.setattr("web.app._build_artifact_store", lambda settings: store)

    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="gl-review-http")
    _execute_with_payload(engine, store, job_uuid, _gl_extracted_payload())

    path = f"/policies/process/jobs/{job_uuid}"
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)

        # 1. GET review page: GL Details card rendered, empty Vehicles/Drivers hidden.
        review_resp = client.get(f"{path}/review")
        assert review_resp.status_code == 200
        html = review_resp.text
        assert "General Liability Details" in html
        assert "Contractors Executive Supervisors" in html
        assert "CG 20 10, CG 20 01, CG 25 03" in html
        assert 'name="gl_details.coverage_trigger"' in html
        assert "Vehicles (" not in html
        assert "Drivers (" not in html

        # 2. POST save with edited GL details.
        save_resp = client.post(
            f"{path}/save",
            data={
                "_csrf": session.csrf_token,
                "expected_state_token": _state_token(html),
                "idempotency_key": "gl-review-save-1",
                "policy_number": "CGL-2026-001",
                "carrier_name": "Example Mutual Insurance Company",
                "underwriter_name": "Example Mutual Casualty Co",
                "naic_number": "12345",
                "insured_name": "Example Builders LLC",
                "business_name": "Example Builders LLC",
                "effective_date": "2026-01-01",
                "expiration_date": "2027-01-01",
                "premium": "$1,850.00",
                "gl_details_present": "1",
                "gl_details.coverage_trigger": "claims_made",
                "gl_details.retroactive_date": "2020-01-01",
                "gl_details.aggregate_applies_per": "location",
                "gl_details.deductible_or_sir_type": "sir",
                "gl_details.deductible_or_sir_amount": "5000",
                "gl_details.deductible_or_sir_basis": "per_claim",
                "gl_details.endorsement_additional_insured_ongoing_ops": "1",
                "gl_details.endorsement_primary_and_noncontributory": "1",
                "gl_details.endorsement_waiver_of_subrogation": "1",
                "gl_details.endorsement_per_location_aggregate": "1",
                "gl_details.endorsement_form_numbers": "CG 20 10, CG 24 04, CG 25 04",
            },
            follow_redirects=False,
        )
        assert save_resp.status_code in (200, 303), save_resp.text

        # 3. Verify saved Policy + PolicyRevision persisted edited GL product_extensions.
        with UnitOfWork(engine) as uow:
            saved_policy = uow.session.query(Policy).filter_by(policy_number="CGL-2026-001").one()
            policy_id = int(saved_policy.id)
            extras = json.loads(saved_policy.extraction_extras or "{}")
            ext = extras["product_extensions"]
            assert ext["general_liability.coverage_trigger"] == "claims_made"
            assert ext["general_liability.retroactive_date"] == "2020-01-01"
            assert ext["general_liability.aggregate_applies_per"] == "location"
            assert ext["general_liability.deductible_or_sir_type"] == "sir"
            assert ext["general_liability.deductible_or_sir_amount"] == 5000
            assert ext["general_liability.deductible_or_sir_basis"] == "per_claim"
            endorsements = ext["general_liability.endorsements"]
            assert endorsements["waiver_of_subrogation"] is True
            assert endorsements["per_project_aggregate"] is False
            assert endorsements["per_location_aggregate"] is True
            assert endorsements["form_numbers"] == ["CG 20 10", "CG 24 04", "CG 25 04"]
            # Classifications from extraction survived the review edit with zero silent drops.
            assert ext["general_liability.classifications"][0]["class_code"] == "91580"

            assert saved_policy.policy_term_id is not None
            revisions = (
                uow.session.query(PolicyRevision)
                .filter_by(policy_term_id=saved_policy.policy_term_id)
                .order_by(PolicyRevision.revision_number.asc())
                .all()
            )
            snap = revisions[-1].canonical_snapshot
            assert snap["product_extensions"]["general_liability.coverage_trigger"] == "claims_made"
            assert snap["product_extensions"]["general_liability.retroactive_date"] == "2020-01-01"

        # 4. GET Policy Detail page: GL Details card displays edited values, empty Vehicles/Drivers hidden.
        detail_resp = client.get(f"/database/policies/{policy_id}")
        assert detail_resp.status_code == 200
        detail_html = detail_resp.text
        assert "General Liability Details" in detail_html
        assert "Claims-Made" in detail_html
        assert "2020-01-01" in detail_html
        assert "Location" in detail_html
        assert "Per-Location Aggregate" in detail_html
        assert "Self-Insured Retention (SIR)" in detail_html
        assert "$5,000" in detail_html
        assert "Waiver of Subrogation" in detail_html
        assert "CG 25 04" in detail_html
        assert "91580" in detail_html
        assert "No vehicles recorded." not in detail_html
        assert "No drivers recorded." not in detail_html


@pytest.mark.parametrize("endpoint", ["review/draft", "save"])
@pytest.mark.parametrize(
    ("amount", "retro_date", "error"),
    [
        ("$5,ooo", "2020-01-01", "Enter a non-negative whole dollar amount."),
        ("$5,000", "x" * 501, "Limit is 500 characters."),
    ],
    ids=["invalid-deductible", "invalid-retro-date"],
)
def test_review_gl_details_preserved_on_validation_error(
    monkeypatch, tmp_path: Path, endpoint, amount, retro_date, error
):
    db_path = tmp_path / "gl_validation.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _session(engine)
    store = InMemoryArtifactStore()
    monkeypatch.setattr("web.app._build_artifact_store", lambda settings: store)
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="gl-validation")
    _execute_with_payload(engine, store, job_uuid, _gl_extracted_payload())

    path = f"/policies/process/jobs/{job_uuid}"
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        token = _state_token(client.get(f"{path}/review").text)
        inputs = {
            "retroactive_date": retro_date,
            "aggregate_applies_other_text": "Per contract",
            "deductible_or_sir_amount": amount,
            "endorsement_form_numbers": "CG 24 04; CG 25 04",
        }
        choices = {
            "coverage_trigger": "claims_made",
            "aggregate_applies_per": "other",
            "deductible_or_sir_type": "sir",
            "deductible_or_sir_basis": "per_claim",
        }
        response = client.post(
            f"{path}/{endpoint}",
            data={
                "_csrf": session.csrf_token,
                "expected_state_token": token,
                "idempotency_key": "gl-invalid",
                "gl_details_present": "1",
                **{f"gl_details.{k}": v for k, v in (inputs | choices).items()},
                "gl_details.endorsement_waiver_of_subrogation": "1",
                "gl_details.endorsement_per_location_aggregate": "1",
            },
            follow_redirects=False,
        )

        html = response.text
        assert error in html
        for field, value in inputs.items():
            assert f'name="gl_details.{field}" value="{value}"' in html
        for field, value in choices.items():
            select = html.split(f'name="gl_details.{field}"', 1)[1].split("</select>", 1)[0]
            assert f'value="{value}" selected' in select
        assert 'name="gl_details.endorsement_waiver_of_subrogation" value="1" checked' in html
        assert 'name="gl_details.endorsement_per_location_aggregate" value="1" checked' in html
        assert 'name="gl_details.endorsement_per_project_aggregate" value="1" checked' not in html
        assert response.status_code == 422
        reloaded = client.get(f"{path}/review").text
        assert 'name="gl_details.deductible_or_sir_amount" value="1000"' in reloaded
        with UnitOfWork(engine) as uow:
            assert uow.session.query(Policy).count() == 0


def test_policy_detail_hides_gl_card_on_auto_and_shows_collapsible_vehicles_on_gl_when_non_empty(
    monkeypatch, tmp_path: Path
):
    db_path = tmp_path / "gl_detail_compare.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _session(engine, role="admin", email="gl-detail@example.test")
    today = business_time.today()

    with UnitOfWork(engine) as uow:
        ca_policy = Policy(
            policy_number="CA-AUTO-9001",
            insured_name="Northwind Logistics LLC",
            carrier_name="Northstar Mutual",
            policy_type="commercial_auto",
            effective_date=today - timedelta(days=10),
            expiration_date=today + timedelta(days=355),
            policy_status="active",
            status="Active",
        )
        ca_policy.vehicles.append(
            Vehicle(
                year=2024,
                make="Freightliner",
                model="Cascadia",
                vin="1FUJHHDR1RL000001",
                vehicle_type="Tractor",
            )
        )
        ca_policy.drivers.append(Driver(full_name="Alex Rivera", is_excluded=False))
        ca_policy.coverages.append(
            Coverage(
                type="Auto Liability",
                coverage_code="AUTO_LIAB_CSL",
                combined_single_limit=1_000_000,
            )
        )

        gl_with_vehicle = Policy(
            policy_number="CGL-WITH-VEH-9002",
            insured_name="Example Builders LLC",
            carrier_name="Example Mutual",
            policy_type="general_liability",
            effective_date=today - timedelta(days=10),
            expiration_date=today + timedelta(days=355),
            policy_status="active",
            status="Active",
            extraction_extras=json.dumps(
                {
                    "product_extensions": {
                        "general_liability.coverage_trigger": "occurrence",
                        "general_liability.aggregate_applies_per": "policy",
                    }
                }
            ),
        )
        gl_with_vehicle.vehicles.append(
            Vehicle(
                year=2023,
                make="Ford",
                model="F-250",
                vin="1FT7W2B60PEC00002",
                vehicle_type="Pickup",
            )
        )
        uow.session.add_all([ca_policy, gl_with_vehicle])
        uow.session.flush()
        ca_id = int(ca_policy.id)
        gl_id = int(gl_with_vehicle.id)
        uow.commit()

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)

        ca_resp = client.get(f"/database/policies/{ca_id}")
        assert ca_resp.status_code == 200
        assert "General Liability Details" not in ca_resp.text
        assert "Freightliner" in ca_resp.text
        assert "Alex Rivera" in ca_resp.text

        gl_resp = client.get(f"/database/policies/{gl_id}")
        assert gl_resp.status_code == 200
        assert "General Liability Details" in gl_resp.text
        assert "<details" in gl_resp.text
        assert "1FT7W2B60PEC00002" in gl_resp.text
        assert "No drivers recorded." not in gl_resp.text


def test_review_retroactive_date_formats_and_unparseable_text_survive_render_and_save(
    monkeypatch, tmp_path: Path
):
    db_path = tmp_path / "gl_retro_dates.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _session(engine, role="admin", email="gl-retro@example.test")
    store = InMemoryArtifactStore()
    monkeypatch.setattr("web.app._build_artifact_store", lambda settings: store)

    cases = [
        ("CGL-RETRO-DASH", "01-01-2020", "2020-01-01", "date"),
        ("CGL-RETRO-SLASH", "2020/01/01", "2020-01-01", "date"),
        ("CGL-RETRO-TEXT", "None / Policy Inception", "None / Policy Inception", "text"),
    ]
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        for idx, (policy_number, raw_retro, expected_value, expected_input_type) in enumerate(
            cases
        ):
            job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key=f"gl-retro-{idx}")
            payload = _gl_extracted_payload()
            payload["policy"]["policy_number"] = policy_number
            payload["product_data"]["general_liability"]["coverage_trigger"] = "claims_made"
            payload["product_data"]["general_liability"]["retroactive_date"] = raw_retro
            _execute_with_payload(engine, store, job_uuid, payload)

            path = f"/policies/process/jobs/{job_uuid}"
            review_resp = client.get(f"{path}/review")
            assert review_resp.status_code == 200
            html = review_resp.text
            match = re.search(
                r'<input[^>]*id="review-gl-retroactive-date"[^>]*>',
                html,
            )
            assert match is not None, "retroactive date input missing"
            input_tag = match.group(0)
            assert f'type="{expected_input_type}"' in input_tag, input_tag
            assert f'value="{expected_value}"' in input_tag, input_tag

            # Submitting the rendered value back through save must preserve retroactive_date.
            save_resp = client.post(
                f"{path}/save",
                data={
                    "_csrf": session.csrf_token,
                    "expected_state_token": _state_token(html),
                    "idempotency_key": f"gl-retro-save-{idx}",
                    "policy_number": policy_number,
                    "carrier_name": "Example Mutual Insurance Company",
                    "insured_name": "Example Builders LLC",
                    "effective_date": "2026-01-01",
                    "expiration_date": "2027-01-01",
                    "gl_details_present": "1",
                    "gl_details.coverage_trigger": "claims_made",
                    "gl_details.retroactive_date": expected_value,
                    "gl_details.aggregate_applies_per": "project",
                },
                follow_redirects=False,
            )
            assert save_resp.status_code in (200, 303), save_resp.text
            with UnitOfWork(engine) as uow:
                saved = uow.session.query(Policy).filter_by(policy_number=policy_number).one()
                ext = json.loads(saved.extraction_extras or "{}")["product_extensions"]
                assert ext["general_liability.retroactive_date"] == expected_value
