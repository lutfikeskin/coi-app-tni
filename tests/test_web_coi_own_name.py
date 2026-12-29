"""Certificates issued in the named insured's own name (holder = the insured)."""

from __future__ import annotations

import re
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from core.application.artifact_storage import InMemoryArtifactStore
from core.application.coi_composition import CoiCompositionService
from core.application.coi_own_name import insured_holder_record, validate_own_name_holder
from core.database import AdditionalInterest, DocumentIssuance, Job, Policy, init_db
from core.platform.unit_of_work import UnitOfWork
from tests.test_web_coi import (
    _CapturingGenerator,
    _patch_capturing_generator,
    _patch_holders,
    _seed_policy,
    _session,
    _settings,
    _write_holders,
)
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter

AI_CLAUSE = "Certificate Holder is also listed as an additional insured"


@pytest.fixture
def world(monkeypatch, tmp_path):
    db_path = tmp_path / "coi-own-name.db"
    holders = tmp_path / "holders.json"
    _write_holders(holders)
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    _patch_holders(monkeypatch, holders)
    _patch_capturing_generator(monkeypatch)
    engine = init_db(str(db_path))
    policy_id = _seed_policy(engine)
    with UnitOfWork(engine) as uow:
        uow.session.get(Policy, policy_id).bitrix_contact_email = "ada@engines.example"
        uow.commit()
    return SimpleNamespace(engine=engine, session=_session(engine), policy_id=policy_id)


def _client():
    return TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter()))


def _clear_insured_address(engine, policy_id: int, *fields: str) -> None:
    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, policy_id)
        for field in fields:
            setattr(policy, field, None)
        uow.commit()


def _own_name_form(world, **extra) -> dict[str, str]:
    return {
        "_csrf": world.session.csrf_token,
        "policy_id": str(world.policy_id),
        "mode": "single",
        "holder_source": "insured",
        "coi_type": "Certificate Holder",
        **extra,
    }


def test_insured_holder_record_uses_the_policy_insured_and_never_fills_gaps():
    policy = SimpleNamespace(
        insured_name="Ada Lovelace",
        insured_address="1 Analytical Way",
        insured_city=None,
        insured_state_code="N/A",
        insured_zip="",
        bitrix_contact_email="ada@engines.example",
        customer=None,
    )
    holder = insured_holder_record(policy)
    assert holder == {
        "name": "Ada Lovelace",
        "address": "1 Analytical Way",
        "city": "",
        "state": "",
        "zip": "",
        "email": "ada@engines.example",
    }
    errors, warnings = validate_own_name_holder(holder, "Certificate Holder")
    assert errors == []
    assert warnings == [
        "The insured's mailing address on the policy has no city, state, ZIP; the "
        "certificate holder box leaves it blank. Check the address before sending."
    ]


@pytest.mark.parametrize("coi_type", ["Additional Insured", "Lienholder"])
def test_own_name_certificates_must_use_the_certificate_holder_type(coi_type):
    holder = {"name": "Ada", "address": "1 Way", "city": "X", "state": "TN", "zip": "1"}
    errors, warnings = validate_own_name_holder(holder, coi_type)
    assert errors == [
        "A certificate in the insured's own name must use the Certificate Holder type."
    ]
    assert warnings == []


def test_create_page_offers_the_insured_as_holder_in_single_mode_only(world):
    with _client() as client:
        client.cookies.set("coi_session", world.session.raw_token)
        single = client.get(f"/coi/create?policy_id={world.policy_id}")
        bulk = client.get(f"/coi/create?policy_id={world.policy_id}&mode=bulk")
        no_policy = client.get("/coi/create?query=nothing-matches")

    type_group = single.text.split('class="coi-radio-row">', 1)[1].split("</div>", 1)[0]
    assert "Use Insured's name" in type_group
    assert (
        f'href="/coi/create?policy_id={world.policy_id}&amp;holder_source=insured"' in single.text
    )
    assert "coi-own-name-trigger" not in bulk.text
    assert "coi-own-name-trigger" not in no_policy.text


def test_own_name_page_fills_the_holder_from_the_insured_and_locks_the_type(world):
    with _client() as client:
        client.cookies.set("coi_session", world.session.raw_token)
        page = client.get(f"/coi/create?policy_id={world.policy_id}&holder_source=insured")

    assert page.status_code == 200
    text = page.text
    assert "Selected holder: <strong>Ada Lovelace</strong> (the named insured, own name)" in text
    assert 'name="holder_source" value="insured"' in text
    assert 'id="holder-name-overlay" type="text" name="holder_name" value="Ada Lovelace"' in text
    assert 'name="holder_address" value="1 Analytical Way"' in text
    assert 'name="holder_city" value="London"' in text
    assert 'name="holder_email" value="ada@engines.example"' in text
    # No library holder is selected, and the library edit form is not offered.
    generate_form = text[text.index('id="create-coi-generate-form"') :]
    generate_form = generate_form[: generate_form.index("</form>")]
    assert 'name="holder" value=' not in generate_form
    assert 'id="edit-holder-popover"' not in text
    radios = dict(
        re.findall(r'value="(Additional Insured|Certificate Holder|Lienholder)"([^>]*)>', text)
    )
    assert "checked" in radios["Certificate Holder"]
    assert "disabled" in radios["Additional Insured"]
    assert "disabled" in radios["Lienholder"]
    assert AI_CLAUSE not in text


def test_own_name_certificate_is_issued_to_the_insured_and_recorded_as_issuance_only(world):
    with _client() as client:
        client.cookies.set("coi_session", world.session.raw_token)
        generated = client.post(
            "/coi/create/generate",
            data=_own_name_form(world, idempotency_key="own-name-1", delivery_action="download"),
            follow_redirects=False,
        )
        assert generated.status_code == 303
        assert client.get(generated.headers["location"]).status_code == 200

    payload, holder = _CapturingGenerator.calls[-1]
    assert payload["coi_type"] == "Certificate Holder"
    assert (holder["name"], holder["address"], holder["city"], holder["state"], holder["zip"]) == (
        "Ada Lovelace",
        "1 Analytical Way",
        "London",
        "EN",
        "EC1A",
    )
    assert AI_CLAUSE not in holder["description"]
    with UnitOfWork(world.engine) as uow:
        job = uow.session.query(Job).filter_by(job_type="coi.generate_pdf").one()
        assert job.request_json["holder_source"] == "insured"
        assert job.request_json["holder"]["name"] == "Ada Lovelace"
        issuance = uow.session.query(DocumentIssuance).one()
        assert issuance.holder_name == "Ada Lovelace"
        assert issuance.additional_interest_id is None
        assert issuance.interest_type == "Certificate Holder"
        # The insured is not added as an additional interest on its own policy.
        assert uow.session.query(AdditionalInterest).count() == 0


def test_own_name_certificate_refuses_other_types(world):
    with _client() as client:
        client.cookies.set("coi_session", world.session.raw_token)
        response = client.post(
            "/coi/create/generate",
            data=_own_name_form(
                world, coi_type="Additional Insured", idempotency_key="own-name-ai"
            ),
            follow_redirects=False,
        )

    assert response.status_code == 422
    assert "must use the Certificate Holder type" in response.text
    assert _CapturingGenerator.calls == []


def test_missing_insured_address_is_flagged_and_left_blank(world):
    _clear_insured_address(world.engine, world.policy_id, "insured_city", "insured_zip")
    with _client() as client:
        client.cookies.set("coi_session", world.session.raw_token)
        preview = client.post("/coi/create/preview", data=_own_name_form(world))

    assert preview.status_code == 200
    assert "The insured&#39;s mailing address on the policy has no city, ZIP" in preview.text
    _payload, holder = _CapturingGenerator.calls[-1]
    assert holder["address"] == "1 Analytical Way"
    assert holder["city"] == ""
    assert holder["zip"] == ""


def test_preview_recovers_the_own_name_selection_from_the_current_url(world):
    with _client() as client:
        client.cookies.set("coi_session", world.session.raw_token)
        preview = client.post(
            "/coi/create/preview",
            data={"_csrf": world.session.csrf_token, "coi_type": "Certificate Holder"},
            headers={
                "HX-Request": "true",
                "HX-Current-URL": (
                    f"http://testserver/coi/create?policy_id={world.policy_id}"
                    "&holder_source=insured"
                ),
            },
        )

    assert preview.status_code == 200
    assert _CapturingGenerator.calls[-1][1]["name"] == "Ada Lovelace"


def test_selecting_another_policy_keeps_the_own_name_choice(world):
    with _client() as client:
        client.cookies.set("coi_session", world.session.raw_token)
        response = client.post(
            "/coi/create/select-policy",
            data={
                "_csrf": world.session.csrf_token,
                "policy_id": str(world.policy_id),
                "holder_source": "insured",
            },
            follow_redirects=False,
        )

    assert response.status_code == 303
    assert "holder_source=insured" in response.headers["location"]


def test_bulk_generation_ignores_the_own_name_flag(world):
    with _client() as client:
        client.cookies.set("coi_session", world.session.raw_token)
        generated = client.post(
            "/coi/create/generate",
            data={
                **_own_name_form(world, idempotency_key="own-name-bulk"),
                "mode": "bulk",
                "holder": "Acme Logistics",
            },
            follow_redirects=False,
        )

    assert generated.status_code == 303
    assert [holder["name"] for _payload, holder in _CapturingGenerator.calls] == ["Acme Logistics"]


def test_own_name_gmail_draft_goes_to_the_customer_without_a_duplicate_cc(world):
    with _client() as client:
        client.cookies.set("coi_session", world.session.raw_token)
        generated = client.post(
            "/coi/create/generate",
            data=_own_name_form(world, idempotency_key="own-name-gmail"),
            follow_redirects=False,
        )
        assert generated.status_code == 303
    job_uuid = re.search(r"[?&]job=([^&]+)", generated.headers["location"]).group(1)

    with UnitOfWork(world.engine) as uow:
        recipients = CoiCompositionService(
            uow.session, InMemoryArtifactStore()
        ).gmail_recipient_defaults(job_uuid)
    assert recipients.to_by_holder == {"Ada Lovelace": "ada@engines.example"}
    assert recipients.cc == ""
