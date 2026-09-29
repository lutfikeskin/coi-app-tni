"""Admin Bitrix Contacts page: preview, confirm, apply."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import core.history_model  # noqa: F401
from core.database import Customer, ExternalReference, Party, Policy, init_db
from core.platform.unit_of_work import UnitOfWork
from tests.bitrix_contact_fakes import FakeBitrixContacts
from tests.policy_app import PolicyService
from tests.test_web_bitrix import WEBHOOK_SECRET, _session, _settings
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter

DANA = {
    "NAME": "Dana",
    "LAST_NAME": "Reyes",
    "PHONE": [{"VALUE": "555-201-7788", "VALUE_TYPE": "WORK"}],
    "EMAIL": [{"VALUE": "dana@example.com", "VALUE_TYPE": "WORK"}],
}


def _seed(engine) -> dict[str, int]:
    ids = {}
    with UnitOfWork(engine) as uow:
        service = PolicyService(uow.session)
        for number, deal_id in (("POL-NEW", "101"), ("POL-NODEAL", None), ("POL-ADOPT", "102")):
            ok, message = service.save_policy_from_extraction(
                {
                    "classification": {"policy_type": "commercial_auto"},
                    "policy": {
                        "policy_number": number,
                        "carrier_name": "GEICO",
                        "insured_name": f"{number} Trucking LLC",
                        "effective_date": "2026-03-04",
                        "expiration_date": "2027-03-04",
                    },
                    "vehicles": [],
                    "drivers": [],
                    "coverages": [],
                }
            )
            assert ok, message
            policy = uow.session.query(Policy).filter_by(policy_number=number).one()
            policy.bitrix_deal_id = deal_id
            ids[number] = int(policy.id)
        party = Party(
            tenant_id=1,
            party_type="person",
            legal_name="Kim Lee",
            display_name="Kim Lee",
            status="active",
        )
        customer = Customer(full_name="Kim Lee", party=party)
        uow.session.add(customer)
        uow.session.flush()
        uow.session.get(Policy, ids["POL-ADOPT"]).customer_id = customer.id
        uow.commit()
    return ids


def _fake() -> FakeBitrixContacts:
    return FakeBitrixContacts(
        {
            "101": {"contactId": 7001, "contactIds": [7001]},
            "102": {"contactId": 7002, "contactIds": [7002]},
        },
        {"7001": DANA, "7002": {"NAME": "Kim", "LAST_NAME": "Lee"}},
    )


@pytest.fixture
def admin_client(monkeypatch, tmp_path):
    db_path = tmp_path / "bitrix-contacts.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("BITRIX_WEBHOOK_URL", WEBHOOK_SECRET)
    engine = init_db(str(db_path))
    ids = _seed(engine)
    session = _session(engine, role="admin", email="admin@example.com")
    fake = _fake()
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        monkeypatch.setattr(client.app.state.runtime, "bitrix_client", lambda: fake.client())
        client.cookies.set("coi_session", session.raw_token)
        yield client, session, engine, ids


def _post(client, session, path, data=None, *, htmx=False):
    headers = {"X-CSRF-Token": session.csrf_token}
    if htmx:
        headers.update({"HX-Request": "true", "HX-Target": "bitrix-contacts-workspace"})
    return client.post(path, data={"_csrf": session.csrf_token, **(data or {})}, headers=headers)


def test_operators_are_forbidden_on_every_route(monkeypatch, tmp_path):
    db_path = tmp_path / "bitrix-contacts-forbidden.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _session(init_db(str(db_path)), role="user", email="operator@example.com")
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        assert client.get("/admin/bitrix-contacts").status_code == 403
        for path in ("/admin/bitrix-contacts/preview", "/admin/bitrix-contacts/apply"):
            assert _post(client, session, path).status_code == 403


def test_post_without_csrf_is_rejected(admin_client):
    client, _, _, _ = admin_client
    response = client.post("/admin/bitrix-contacts/preview", data={})
    assert response.status_code == 403


def test_page_lists_in_admin_nav_and_hides_the_webhook(admin_client):
    client, _, _, _ = admin_client
    page = client.get("/admin/bitrix-contacts")
    assert page.status_code == 200
    assert "Bitrix Contacts" in page.text
    assert "Preview from Bitrix" in page.text
    assert 'href="/admin/bitrix-contacts"' in page.text
    assert "secret-token-abc" not in page.text


def test_preview_then_apply_with_confirmation(admin_client):
    client, session, engine, ids = admin_client

    full = _post(client, session, "/admin/bitrix-contacts/preview")
    assert full.status_code == 200
    assert "<html" in full.text.lower()
    assert "Checked 3 policies." in full.text
    assert "Dana Reyes" in full.text
    assert "555-201-7788" in full.text
    assert "No Bitrix deal" in full.text

    fragment = _post(client, session, "/admin/bitrix-contacts/preview", htmx=True)
    assert fragment.status_code == 200
    assert "<html" not in fragment.text.lower()
    assert 'id="bitrix-contacts-workspace"' in fragment.text
    stored = client.app.state.bitrix_contact_preview_store.get(session.id)
    assert stored is not None

    no_confirm = _post(
        client,
        session,
        "/admin/bitrix-contacts/apply",
        {"preview_token": stored.preview_token, "adopt": str(ids["POL-ADOPT"])},
        htmx=True,
    )
    assert no_confirm.status_code == 422
    assert "Check the box to apply." in no_confirm.text
    # The form and the ticked attachment survive the failed request.
    assert "Dana Reyes" in no_confirm.text
    assert f'value="{ids["POL-ADOPT"]}" aria-label' in no_confirm.text
    assert "checked" in no_confirm.text.split(f'value="{ids["POL-ADOPT"]}"')[1].split(">")[0]

    stale = _post(
        client,
        session,
        "/admin/bitrix-contacts/apply",
        {"preview_token": "not-the-token", "confirm": "1"},
        htmx=True,
    )
    assert stale.status_code == 409
    assert "Preview again." in stale.text

    applied = _post(
        client,
        session,
        "/admin/bitrix-contacts/apply",
        {"preview_token": stored.preview_token, "confirm": "1"},
        htmx=True,
    )
    assert applied.status_code == 200
    assert "created and linked 1 new contact" in applied.text
    assert client.app.state.bitrix_contact_preview_store.get(session.id) is None

    with UnitOfWork(engine) as uow:
        new_policy = uow.session.get(Policy, ids["POL-NEW"])
        assert new_policy.customer is not None
        assert new_policy.customer.full_name == "Dana Reyes"
        # The adoptable row was not ticked on the successful apply.
        adopt_customer = uow.session.get(Policy, ids["POL-ADOPT"]).customer
        assert adopt_customer.full_name == "Kim Lee"
        assert adopt_customer.party.contact_points == []


def test_apply_all_attaches_adoptable_rows(admin_client):
    client, session, engine, _ids = admin_client
    _post(client, session, "/admin/bitrix-contacts/preview")
    stored = client.app.state.bitrix_contact_preview_store.get(session.id)

    applied = _post(
        client,
        session,
        "/admin/bitrix-contacts/apply",
        {"preview_token": stored.preview_token, "confirm": "1", "adopt_all": "1"},
    )

    assert applied.status_code == 200
    assert "attached Bitrix details to 1 current contact" in applied.text
    with UnitOfWork(engine) as uow:
        refs = {ref.external_id for ref in uow.session.query(ExternalReference)}
    assert refs == {"7001", "7002"}


def test_preview_without_webhook_says_so(monkeypatch, tmp_path):
    db_path = tmp_path / "bitrix-contacts-nohook.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.delenv("BITRIX_WEBHOOK_URL", raising=False)
    session = _session(init_db(str(db_path)), role="admin", email="admin@example.com")
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get("/admin/bitrix-contacts")
        assert "Bitrix is not connected" in page.text
        response = _post(client, session, "/admin/bitrix-contacts/preview")
    assert response.status_code == 200
    assert "Bitrix is not connected" in response.text
