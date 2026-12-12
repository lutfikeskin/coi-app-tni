"""Editing a holder library entry from Create COI: name, address and email."""

from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from core.application.coi_query import CoiQueryService
from core.application.errors import ApplicationValidationError, ConflictError
from core.database import AuditEvent, CoiHolder, DocumentIssuance, Job, init_db
from core.platform.unit_of_work import UnitOfWork
from modules.coi.holders import load_coi_holders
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

ACME_STORED = {
    "name": "Acme Logistics",
    "address": "100 Dock St",
    "city": "Seattle",
    "state": "WA",
    "zip": "98101",
    "email": "coi@acme.example",
}


def _db_holder(engine, *, tenant_id: int = 1, **values) -> None:
    record = {**ACME_STORED, **values}
    with UnitOfWork(engine) as uow:
        uow.session.add(
            CoiHolder(tenant_id=tenant_id, name_key=record["name"].casefold(), **record)
        )
        uow.commit()


def _edit_form(csrf: str, policy_id: int | None, **changes) -> dict[str, str]:
    form = {
        "_csrf": csrf,
        "policy_id": "" if policy_id is None else str(policy_id),
        "original_name": ACME_STORED["name"],
        **{f"expected_{field}": value for field, value in ACME_STORED.items()},
        **ACME_STORED,
    }
    form.update(changes)
    return form


def _client():
    return TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter()))


@pytest.fixture
def world(monkeypatch, tmp_path):
    db_path = tmp_path / "coi-holder-edit.db"
    holders = tmp_path / "holders.json"
    holders.write_text("[]", encoding="utf-8")
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    _patch_holders(monkeypatch, holders)
    engine = init_db(str(db_path))
    return engine, holders


def _library(engine, holders, tenant_id: int = 1) -> dict:
    with UnitOfWork(engine) as uow:
        return load_coi_holders(holders, session=uow.session, tenant_id=tenant_id)


def test_selected_holder_shows_an_edit_form_with_its_stored_values(world):
    engine, _holders = world
    _db_holder(engine)
    session = _session(engine)
    policy_id = _seed_policy(engine)

    with _client() as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get(f"/coi/create?policy_id={policy_id}&holder=Acme%20Logistics")
        bulk = client.get(f"/coi/create?policy_id={policy_id}&holder=Acme%20Logistics&mode=bulk")

    assert page.status_code == 200
    assert 'id="edit-holder-popover"' in page.text
    assert 'action="/coi/create/holders/edit"' in page.text
    assert 'name="original_name" value="Acme Logistics"' in page.text
    assert 'name="expected_email" value="coi@acme.example"' in page.text
    assert (
        'id="edit-holder-email" type="text" inputmode="email" name="email" value="coi@acme.example"'
        in (page.text)
    )
    # Bulk mode has no single selected holder to edit.
    assert 'id="edit-holder-popover"' not in bulk.text


def test_edit_holder_saves_name_address_and_email_and_audits_field_names(world):
    engine, holders = world
    _db_holder(engine)
    session = _session(engine)
    policy_id = _seed_policy(engine)

    with _client() as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.post(
            "/coi/create/holders/edit",
            data=_edit_form(
                session.csrf_token,
                policy_id,
                name="Acme Logistics West",
                address="7 Pier Rd",
                city="Tacoma",
                zip="98402",
                email="certs@acme.example",
            ),
            follow_redirects=False,
        )
        assert response.status_code == 303
        location = response.headers["location"]
        assert "holder=Acme+Logistics+West" in location
        assert f"policy_id={policy_id}" in location
        assert "Acme Logistics West" in client.get(location).text

    library = _library(engine, holders)
    assert "Acme Logistics" not in library
    assert library["Acme Logistics West"] == {
        "name": "Acme Logistics West",
        "address": "7 Pier Rd",
        "city": "Tacoma",
        "state": "WA",
        "zip": "98402",
        "email": "certs@acme.example",
    }
    with UnitOfWork(engine) as uow:
        row = uow.session.query(CoiHolder).one()
        assert row.name_key == "acme logistics west"
        audit = uow.session.query(AuditEvent).filter_by(action="coi.holder_updated").one()
        assert audit.object_id == "Acme Logistics West"
        assert audit.actor_email == "operator@example.com"
        assert audit.metadata_json == {
            "changed_fields": ["address", "city", "email", "name", "zip"]
        }


def test_edit_holder_requires_a_session_the_capability_and_csrf(world):
    engine, holders = world
    _db_holder(engine)
    operator = _session(engine)
    no_access = _session(engine, role="denied", email="denied@example.com")
    policy_id = _seed_policy(engine)
    changed = {"address": "1 Hijack Way"}

    with _client() as client:
        anonymous = client.post(
            "/coi/create/holders/edit",
            data=_edit_form(operator.csrf_token, policy_id, **changed),
            follow_redirects=False,
        )
        assert anonymous.status_code in {401, 403}

        # Every role that can hold a session has coi.compose; a denied user is refused.
        client.cookies.set("coi_session", no_access.raw_token)
        refused = client.post(
            "/coi/create/holders/edit",
            data=_edit_form(no_access.csrf_token, policy_id, **changed),
            follow_redirects=False,
        )
        assert refused.status_code in {401, 403}

        client.cookies.set("coi_session", operator.raw_token)
        missing_csrf = client.post(
            "/coi/create/holders/edit",
            data={k: v for k, v in _edit_form("", policy_id, **changed).items() if k != "_csrf"},
            follow_redirects=False,
        )
        assert missing_csrf.status_code == 403
        bad_csrf = client.post(
            "/coi/create/holders/edit",
            data=_edit_form("not-the-token", policy_id, **changed),
            follow_redirects=False,
        )
        assert bad_csrf.status_code == 403

    assert _library(engine, holders)["Acme Logistics"]["address"] == "100 Dock St"
    with UnitOfWork(engine) as uow:
        assert uow.session.query(AuditEvent).filter_by(action="coi.holder_updated").count() == 0


def test_edit_holder_only_touches_the_policy_tenant_library(world):
    engine, holders = world
    _db_holder(engine, tenant_id=1)
    _db_holder(engine, tenant_id=2, address="200 Tenant Two Ave")
    session = _session(engine)
    tenant_two_policy = _seed_policy(engine, tenant_id=2)

    with _client() as client:
        client.cookies.set("coi_session", session.raw_token)
        form = _edit_form(session.csrf_token, tenant_two_policy, address="3 Moved St")
        form["expected_address"] = "200 Tenant Two Ave"
        response = client.post("/coi/create/holders/edit", data=form, follow_redirects=False)
        assert response.status_code == 303

    assert _library(engine, holders, tenant_id=2)["Acme Logistics"]["address"] == "3 Moved St"
    assert _library(engine, holders, tenant_id=1)["Acme Logistics"]["address"] == "100 Dock St"


def test_edit_holder_refuses_a_duplicate_name_and_keeps_the_typed_values(world):
    engine, holders = world
    _db_holder(engine)
    _db_holder(engine, name="Beta Brokers", email="")
    session = _session(engine)
    policy_id = _seed_policy(engine)

    with _client() as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.post(
            "/coi/create/holders/edit",
            data=_edit_form(
                session.csrf_token, policy_id, name="beta brokers", address="9 Typed Ln"
            ),
            follow_redirects=False,
        )

    assert response.status_code == 422
    assert "A holder with this name already exists." in response.text
    # The form comes back open (no popover attribute) with what was typed.
    edit_tag = re.search(r'<div id="edit-holder-popover"[^>]*>', response.text)
    assert edit_tag is not None
    assert "coi-holder-popover-inline" in edit_tag.group(0)
    assert " popover " not in edit_tag.group(0)
    assert 'name="name" value="beta brokers"' in response.text
    assert 'name="address" value="9 Typed Ln"' in response.text
    library = _library(engine, holders)
    assert library["Acme Logistics"]["address"] == "100 Dock St"
    assert library["Beta Brokers"]["address"] == "100 Dock St"


def test_edit_holder_refuses_a_holder_changed_since_the_form_was_shown(world):
    engine, holders = world
    _db_holder(engine)
    session = _session(engine)
    policy_id = _seed_policy(engine)

    with _client() as client:
        client.cookies.set("coi_session", session.raw_token)
        form = _edit_form(session.csrf_token, policy_id, address="5 Stale Form Rd")
        form["expected_address"] = "an address the form showed earlier"
        response = client.post("/coi/create/holders/edit", data=form, follow_redirects=False)

    assert response.status_code == 409
    assert "Someone changed this holder after you opened the form." in response.text
    assert 'name="address" value="5 Stale Form Rd"' in response.text
    assert _library(engine, holders)["Acme Logistics"]["address"] == "100 Dock St"


@pytest.mark.parametrize("change", ["email", "rename"])
def test_edit_refuses_a_concurrent_change_between_validation_and_save(world, monkeypatch, change):
    engine, holders = world
    _db_holder(engine)
    session = _session(engine)
    policy_id = _seed_policy(engine)
    save = CoiQueryService._save_holder

    def save_after_other_editor(self, **kwargs):
        with UnitOfWork(engine) as other:
            row = other.session.query(CoiHolder).one()
            if change == "email":
                row.email = "new@acme.example"
            else:
                row.name, row.name_key = "Acme West", "acme west"
            other.commit()
        return save(self, **kwargs)

    monkeypatch.setattr(CoiQueryService, "_save_holder", save_after_other_editor)
    with _client() as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.post(
            "/coi/create/holders/edit",
            data=_edit_form(session.csrf_token, policy_id, address="Stale edit"),
            follow_redirects=False,
        )

    assert response.status_code == 409
    assert 'name="address" value="Stale edit"' in response.text
    library = _library(engine, holders)
    if change == "email":
        assert library["Acme Logistics"] == {**ACME_STORED, "email": "new@acme.example"}
    else:
        assert set(library) == {"Acme West"}


@pytest.mark.parametrize("change", ["renamed", "removed"])
def test_edit_keeps_the_typed_values_when_the_holder_was_renamed_or_removed(world, change):
    engine, holders = world
    _db_holder(engine)
    session = _session(engine)
    policy_id = _seed_policy(engine)
    with UnitOfWork(engine) as uow:
        row = uow.session.query(CoiHolder).filter_by(name="Acme Logistics").one()
        if change == "renamed":
            row.name, row.name_key = "Acme Renamed", "acme renamed"
        else:
            uow.session.delete(row)
        uow.commit()

    with _client() as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.post(
            "/coi/create/holders/edit",
            data=_edit_form(session.csrf_token, policy_id, city="TypedCityXYZ"),
            follow_redirects=False,
        )

    assert response.status_code == 409
    assert "Someone renamed or removed this holder after you opened the form." in response.text
    assert re.search(r'<div id="edit-holder-popover"[^>]*coi-holder-popover-inline', response.text)
    assert 'name="city" value="TypedCityXYZ"' in response.text
    library = _library(engine, holders)
    assert "Acme Logistics" not in library
    assert all(entry.get("city") != "TypedCityXYZ" for entry in library.values())


def test_edit_holder_requires_a_name(world):
    engine, holders = world
    _db_holder(engine)
    session = _session(engine)
    policy_id = _seed_policy(engine)

    with _client() as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.post(
            "/coi/create/holders/edit",
            data=_edit_form(session.csrf_token, policy_id, name="   "),
            follow_redirects=False,
        )

    assert response.status_code == 422
    assert "Holder name is required." in response.text
    assert "Acme Logistics" in _library(engine, holders)


def test_file_seeded_holder_keeps_its_name_but_can_change_address_and_email(world):
    engine, holders = world
    _write_holders(holders)
    session = _session(engine)
    policy_id = _seed_policy(engine)

    with _client() as client:
        client.cookies.set("coi_session", session.raw_token)
        renamed = client.post(
            "/coi/create/holders/edit",
            data=_edit_form(session.csrf_token, policy_id, name="Acme Renamed"),
            follow_redirects=False,
        )
        assert renamed.status_code == 422
        assert "cannot be renamed here" in renamed.text

        moved = client.post(
            "/coi/create/holders/edit",
            data=_edit_form(
                session.csrf_token,
                policy_id,
                address="8 New Dock St",
                email="new@acme.example",
            ),
            follow_redirects=False,
        )
        assert moved.status_code == 303

    library = _library(engine, holders)
    assert "Acme Renamed" not in library
    assert library["Acme Logistics"]["address"] == "8 New Dock St"
    assert library["Acme Logistics"]["email"] == "new@acme.example"
    # The legacy file itself is never rewritten.
    assert load_coi_holders(holders)["Acme Logistics"]["address"] == "100 Dock St"


def test_edit_that_changes_nothing_writes_nothing(world):
    engine, _holders = world
    _write_holders(_holders)
    session = _session(engine)
    policy_id = _seed_policy(engine)

    with _client() as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.post(
            "/coi/create/holders/edit",
            data=_edit_form(session.csrf_token, policy_id),
            follow_redirects=False,
        )
        assert response.status_code == 303

    with UnitOfWork(engine) as uow:
        assert uow.session.query(CoiHolder).count() == 0
        assert uow.session.query(AuditEvent).filter_by(action="coi.holder_updated").count() == 0


def test_issued_certificates_keep_the_holder_they_were_issued_with(world, monkeypatch):
    engine, holders = world
    _db_holder(engine)
    session = _session(engine)
    policy_id = _seed_policy(engine)
    _patch_capturing_generator(monkeypatch)

    with _client() as client:
        client.cookies.set("coi_session", session.raw_token)
        generated = client.post(
            "/coi/create/generate",
            data={
                "_csrf": session.csrf_token,
                "policy_id": str(policy_id),
                "holder": "Acme Logistics",
                "coi_type": "Certificate Holder",
                "idempotency_key": "before-holder-edit",
                "delivery_action": "download",
            },
            follow_redirects=False,
        )
        assert generated.status_code == 303
        downloaded = client.get(generated.headers["location"])
        assert downloaded.status_code == 200

        edited = client.post(
            "/coi/create/holders/edit",
            data=_edit_form(
                session.csrf_token, policy_id, name="Acme Renamed", address="1 Later St"
            ),
            follow_redirects=False,
        )
        assert edited.status_code == 303

    assert _CapturingGenerator.calls[0][1]["address"] == "100 Dock St"
    with UnitOfWork(engine) as uow:
        issuance = uow.session.query(DocumentIssuance).one()
        assert issuance.holder_name == "Acme Logistics"
        assert "100 Dock St" in (issuance.holder_address or "")
        job = uow.session.query(Job).filter(Job.job_type.like("coi.%pdf%")).one()
        assert job.request_json["holder"]["name"] == "Acme Logistics"
        assert job.request_json["holder"]["address"] == "100 Dock St"
    assert "Acme Renamed" in _library(engine, holders)


def test_assistant_address_update_still_leaves_name_and_email(world):
    engine, holders = world
    _db_holder(engine)
    with UnitOfWork(engine) as uow:
        service = CoiQueryService(uow.session, holders_path=holders)
        option = service.update_holder(
            name="acme logistics",
            address="2 Agent Way",
            city="Spokane",
            state="WA",
            zip_code="99201",
            expected={key: ACME_STORED[key] for key in ("address", "city", "state", "zip")},
        )
        uow.commit()
    assert option.name == "Acme Logistics"
    stored = _library(engine, holders)["Acme Logistics"]
    assert (stored["address"], stored["email"]) == ("2 Agent Way", "coi@acme.example")
    with UnitOfWork(engine) as uow:
        audit = uow.session.query(AuditEvent).filter_by(action="coi.holder_updated").one()
        assert audit.metadata_json == {"changed_fields": ["address", "city", "zip"]}


def test_edit_holder_service_rejects_unknown_and_stale_holders(world):
    engine, holders = world
    _db_holder(engine)
    with UnitOfWork(engine) as uow:
        service = CoiQueryService(uow.session, holders_path=holders)
        with pytest.raises(ApplicationValidationError):
            service.edit_holder(
                original_name="Nobody LLC",
                name="Nobody LLC",
                address="",
                city="",
                state="",
                zip_code="",
                email="",
            )
        with pytest.raises(ConflictError):
            service.edit_holder(
                original_name="Acme Logistics",
                name="Acme Logistics",
                address="1 Other St",
                city="Seattle",
                state="WA",
                zip_code="98101",
                email="coi@acme.example",
                expected={**ACME_STORED, "email": "older@acme.example"},
            )
