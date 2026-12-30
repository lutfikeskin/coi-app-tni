"""Cross-policy COI composition uses only authorized, current coverage sources."""

from datetime import timedelta

import fitz
import pytest
from fastapi.testclient import TestClient

from core import business_time
from core.application.artifact_storage import InMemoryArtifactStore
from core.application.coi_composition import CoiCompositionService
from core.application.coi_coverage_overrides import CoiCoverageFormInput
from core.application.coi_query import CoiQueryService
from core.application.errors import ApplicationValidationError, ResourceNotFoundError
from core.database import Coverage, Customer, Policy, Vehicle, init_db
from core.platform.unit_of_work import UnitOfWork
from modules.coi.generator import COIGenerator
from tests.baseline_fixtures import seed_policy_master_term_and_baseline
from tests.test_web_coi import _patch_holders, _session, _settings, _write_holders
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter


def seed_portfolio(session):
    today = business_time.today()
    customer = Customer(full_name="Synthetic Fleet")
    session.add(customer)
    session.flush()
    policies = []
    for i, kind in enumerate(("PD", "NTL", "GL"), 1):
        policy = Policy(
            insured_name="Synthetic Fleet",
            customer_id=customer.id,
            policy_number=f"SYN-{kind}",
            policy_type="commercial_auto" if kind != "GL" else "general_liability",
            carrier_name=f"Insurer {kind}",
            naic_number=str(i) * 5,
            effective_date=today - timedelta(days=10 * i),
            expiration_date=today + timedelta(days=250 + i),
            status="active",
            policy_status="active",
        )
        session.add(policy)
        if kind == "PD":
            for num in (1, 2):
                vehicle = Vehicle(year=2024, make="Demo", model="Test", vin=str(num) * 17)
                policy.vehicles.append(vehicle)
                for code in ("COMP", "COLL"):
                    policy.coverages.append(
                        Coverage(
                            coverage_code=code,
                            family="physical_damage",
                            vehicle=vehicle,
                            deductible=500 * num,
                        )
                    )
        elif kind == "NTL":
            policy.coverages.append(
                Coverage(
                    coverage_code="NTL",
                    family="non_trucking_liability",
                    combined_single_limit=1000000,
                )
            )
        else:
            policy.coverages.extend(
                [
                    Coverage(
                        coverage_code="GL_OCCURRENCE",
                        family="general_liability",
                        per_occurrence=750000,
                    ),
                    Coverage(
                        coverage_code="GL_AGGREGATE", family="general_liability", aggregate=1500000
                    ),
                ]
            )
        session.flush()
        seed_policy_master_term_and_baseline(session, policy)
        policies.append(policy)
    session.flush()
    return policies


@pytest.fixture()
def setup(tmp_path, monkeypatch):
    path = tmp_path / "sources.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(path))
    holders = tmp_path / "holders.json"
    _write_holders(holders)
    _patch_holders(monkeypatch, holders)
    engine = init_db(str(path))
    with UnitOfWork(engine) as uow:
        primary, ntl, gl = seed_portfolio(uow.session)
        ids = primary.id, ntl.id, gl.id, primary.vehicles[1].id
        uow.commit()
    return engine, ids


def _submission(session, ids):
    pid, _, _, vehicle_id = ids
    defaults = CoiQueryService(session).compose_defaults(session.get(Policy, pid))
    return {
        "policy_id": pid,
        "holder_name": "Acme Logistics",
        "coi_type": "Certificate Holder",
        "vehicle_ids": [vehicle_id],
        "coverage": CoiCoverageFormInput(
            include_physical_damage=True,
            gl_source=defaults.gl_options[0][0],
            ntl_source=defaults.ntl_options[0][0],
        ),
    }


def test_certificate_prints_three_policies_with_their_own_terms_and_insurers(setup):
    engine, ids = setup
    with UnitOfWork(engine) as uow:
        service = CoiCompositionService(uow.session, InMemoryArtifactStore())
        args = _submission(uow.session, ids)
        prepared = service.prepare_single(**args)
        assert not prepared.validation.errors
        assert set(prepared.request_json["coverage_sources"]) == {"ntl", "gl"}
        assert prepared.payload["comp_deductible"] == "$1,000"
        assert prepared.payload["gl_fire_damage_limit"] == ""
        pdf = COIGenerator().generate_coi(prepared.payload, prepared.holder)
        with fitz.open("pdf", pdf) as document:
            text = document[0].get_text()
        for idx, code in enumerate(("PD", "NTL", "GL"), 1):
            assert f"SYN-{code}" in text
            assert f"Insurer {code}" in text
            assert str(idx) * 5 in text
            policy = uow.session.get(Policy, ids[idx - 1])
            for d in (policy.effective_date, policy.expiration_date):
                assert d.strftime("%m/%d/%Y") in text
        assert "750,000" in text and "1,500,000" in text
        assert "1,000,000" in text and "1,000" in text
        assert "2" * 17 in text and "1" * 17 not in text


@pytest.mark.parametrize(
    "mutation",
    [
        "different_customer",
        "other_business",
        "changed_term",
        "other_insured",
        "expired",
        "stale",
        "wrong_line",
        "other_tenant",
        "wrong_vehicle",
    ],
)
def test_recheck_each_source_at_issue(setup, mutation):
    engine, ids = setup
    with UnitOfWork(engine) as uow:
        session = uow.session
        args = _submission(session, ids)
        ntl = session.get(Policy, ids[1])
        if mutation == "different_customer":
            ntl.customer_id = None
        elif mutation == "other_business":
            session.get(Policy, ids[0]).business_name = "First fleet"
            ntl.business_name = "Second fleet"
        elif mutation == "changed_term":
            ntl.policy_term.expiration_date = business_time.today()
        elif mutation == "other_insured":
            ntl.insured_name = "Other fleet"
        elif mutation == "expired":
            ntl.expiration_date = business_time.today() - timedelta(days=1)
        elif mutation == "stale":
            ntl.version += 1
        elif mutation == "wrong_line":
            ntl.coverages[0].coverage_code = "AUTO_LIAB_CSL"
        elif mutation == "other_tenant":
            other = Policy(
                customer_id=ntl.customer_id,
                insured_name=ntl.insured_name,
                policy_number="OTHER",
                policy_type="commercial_auto",
                carrier_name="Test",
                effective_date=ntl.effective_date,
                expiration_date=ntl.expiration_date,
            )
            other.coverages.append(
                Coverage(
                    coverage_code="NTL",
                    family="non_trucking_liability",
                    combined_single_limit=1000000,
                )
            )
            session.add(other)
            session.flush()
            seed_policy_master_term_and_baseline(session, other, tenant_id=2)
            p = session.get(Policy, ids[0])
            args["coverage"] = CoiCoverageFormInput(
                ntl_source=f"{p.id}.{p.version}.{other.id}.{other.version}"
            )
        else:
            ntl.vehicles.append(Vehicle(vin="3" * 17))
        session.flush()
        with pytest.raises(ApplicationValidationError):
            CoiCompositionService(session, InMemoryArtifactStore()).prepare_single(**args)


@pytest.mark.parametrize("kind", ["Certificate Holder", "Lienholder"])
def test_stale_vehicle_description_is_refreshed_without_losing_notes(setup, kind):
    engine, ids = setup
    with UnitOfWork(engine) as uow:
        service = CoiCompositionService(uow.session, InMemoryArtifactStore())
        args = _submission(uow.session, ids)
        primary = uow.session.get(Policy, ids[0])
        args["coi_type"] = kind
        first = service.workflow.default_description(
            primary, kind, primary.vehicles[:1], args["holder_name"]
        )
        prepared = service.prepare_single(**args, description=first + "\nPreserve my notes")
        text = prepared.holder["description"]
        assert "Preserve my notes" in text
        assert "2" * 17 in text and "1" * 17 not in text
        assert "$500" not in text
        if kind == "Lienholder":
            assert text.count("$1,000") == 2


@pytest.mark.parametrize("auto", [False, True])
def test_form_fields_link_each_policy_to_the_right_letter_and_row(setup, monkeypatch, auto):
    from dataclasses import replace

    engine, ids = setup
    with UnitOfWork(engine) as uow:
        service = CoiCompositionService(uow.session, InMemoryArtifactStore())
        args = _submission(uow.session, ids)
        if auto:
            args["coverage"] = replace(
                args["coverage"], has_auto_liability=True, liability_limit="$500,000"
            )
        prepared = service.prepare_single(**args)
        monkeypatch.setattr(fitz.Document, "bake", lambda self: None)
        pdf = COIGenerator().generate_coi(prepared.payload, prepared.holder)
        with fitz.open("pdf", pdf) as document:
            fields = {w.field_name.split(".")[-1]: w.field_value for w in document[0].widgets()}
        assert fields["GeneralLiability_InsurerLetterCode_A[0]"] == "A"
        assert fields["OtherPolicy_InsurerLetterCode_A[0]"] == "B"
        assert fields["OtherPolicy_PolicyNumberIdentifier_A[0]"] == "SYN-PD"
        assert fields["Policy_GeneralLiability_PolicyNumberIdentifier_A[0]"] == "SYN-GL"
        gl = fields["GeneralLiability_InsurerLetterCode_A[0]"]
        assert fields[f"Insurer_FullName_{gl}[0]"] == "Insurer GL"
        letter = fields["Vehicle_InsurerLetterCode_A[0]"]
        assert fields[f"Insurer_FullName_{letter}[0]"] == ("Insurer PD" if auto else "Insurer NTL")
        assert fields["Policy_AutomobileLiability_PolicyNumberIdentifier_A[0]"] == (
            "SYN-PD" if auto else "SYN-NTL"
        )
        if auto:
            remarks = fields["CertificateOfLiabilityInsurance_ACORDForm_RemarkText_A[0]"]
            assert "Insurer C" in remarks and "SYN-NTL" in remarks
            assert fields["Insurer_FullName_C[0]"] == "Insurer NTL"


def test_preview_expires_when_a_source_changes(setup):
    engine, ids = setup
    with UnitOfWork(engine) as uow:
        service = CoiCompositionService(uow.session, InMemoryArtifactStore())
        preview = service.generate_preview(**_submission(uow.session, ids)).preview
        assert service.load_preview_bytes(preview.job_uuid)[0].startswith(b"%PDF")
        uow.session.get(Policy, ids[2]).version += 1
        uow.session.flush()
        with pytest.raises(ResourceNotFoundError):
            service.load_preview_bytes(preview.job_uuid)


def test_multi_policy_generation_preserves_sources_and_is_idempotent(setup):
    engine, ids = setup
    with UnitOfWork(engine) as uow:
        service = CoiCompositionService(uow.session, InMemoryArtifactStore())
        args = _submission(uow.session, ids)
        first = service.generate_single(**args, idempotency_key="multi-policy-demo")
        assert first.job.created and first.job.artifact_ready
        request = service.job_request(first.job.job_uuid)
        assert request["coverage_sources"] == args["coverage"].source_keys
        assert request["has_general_liability"] and request["has_non_trucking_liability"]
        assert request["gl_occurrence_limit"] == "$750,000"
        assert "1,000,000" in request["non_trucking_liability_limit"]
        second = service.generate_single(**args, idempotency_key="multi-policy-demo")
        assert second.job.job_uuid == first.job.job_uuid
        assert not second.job.created


def test_source_choices_are_rendered_and_survive_vehicle_reselection(setup):
    engine, ids = setup
    session = _session(engine)
    with UnitOfWork(engine) as uow:
        coverage = _submission(uow.session, ids)["coverage"]
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get("/coi/create", params={"policy_id": ids[0], "holder": "Acme Logistics"})
        assert page.status_code == 200
        assert "SYN-NTL" in page.text and "SYN-GL" in page.text
        data = {
            "_csrf": session.csrf_token,
            "policy_id": str(ids[0]),
            "holder": "Acme Logistics",
            "coi_type": "Certificate Holder",
            "include_physical_damage": "on",
            "vehicle_id": str(ids[3]),
            "ntl_source": coverage.ntl_source,
            "gl_source": coverage.gl_source,
        }
        response = client.post("/coi/create/compose-defaults", data=data)
        assert response.status_code == 200
        for key in (coverage.ntl_source, coverage.gl_source):
            assert f'value="{key}" selected' in response.text
        assert 'value="$1,000" readonly' in response.text
        data["coi_type"] = "Lienholder"
        del data["include_physical_damage"]
        lienholder = client.post("/coi/create/compose-defaults", data=data)
        assert lienholder.status_code == 200
        assert 'name="physical_damage_addl_insd"' in lienholder.text
        assert 'name="physical_damage_subr_wvd"' in lienholder.text
        assert 'name="include_physical_damage"' not in lienholder.text


@pytest.mark.parametrize("edited", [False, True])
def test_typed_lienholder_deductibles_match_in_the_box_and_the_remarks(setup, edited):
    """Without a Comp/Coll schedule the operator types the amounts; both places print them."""
    engine, ids = setup
    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, ids[0])
        policy.coverages.clear()
        uow.session.flush()
        service = CoiCompositionService(uow.session, InMemoryArtifactStore())
        standard = service.workflow.default_description(
            policy, "Lienholder", policy.vehicles[1:], "Acme Logistics"
        )
        prepared = service.prepare_single(
            policy_id=ids[0],
            holder_name="Acme Logistics",
            coi_type="Lienholder",
            vehicle_ids=[ids[3]],
            description=standard + "\nPreserve my notes" if edited else None,
            coverage=CoiCoverageFormInput(comp_deductible="$1,000", coll_deductible="2500"),
        )
        assert prepared.payload["comp_deductible"] == "$1,000"
        assert "Comp Ded: $1,000 / Coll Ded: $2,500" in prepared.holder["description"]
        assert ("Preserve my notes" in prepared.holder["description"]) is edited
