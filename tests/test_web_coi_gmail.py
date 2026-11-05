"""Web tests for Gmail draft creation from the Create COI job page (Phase C)."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from pathlib import Path

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

import core.coi_draft_operations as operations_module
import core.gmail_credentials as gmail_credentials_module
from core import business_time
from core.application.web_sessions import WebSessionService
from core.database import (
    AdditionalInterest,
    AppUser,
    COIEmailOperation,
    Coverage,
    Customer,
    GmailOAuthCredential,
    Policy,
    Vehicle,
    init_db,
)
from core.gmail_service import GMAIL_COMPOSE_SCOPE
from core.platform.unit_of_work import UnitOfWork
from tests.baseline_fixtures import seed_policy_master_term_and_baseline
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter
from web.settings import WebSettings

_ENCRYPTION_KEY = Fernet.generate_key().decode("ascii")


def _add_customer(engine, policy_id, email):
    with UnitOfWork(engine) as uow:
        customer = Customer(full_name="Example Customer", primary_email=email)
        uow.session.add(customer)
        uow.session.get(Policy, policy_id).customer = customer
        uow.commit()


def _draft_form(session, policy_id, *, mode="single", holders=None, key="gmail-flow"):
    return {
        "_csrf": session.csrf_token,
        "policy_id": str(policy_id),
        "holder": holders or ["Acme Logistics"],
        "mode": mode,
        "coi_type": "Certificate Holder",
        "idempotency_key": key,
        "delivery_action": "draft",
    }


def _settings(*, configured: bool = True) -> WebSettings:
    return WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
        google_client_id="gmail-client-id" if configured else "",
        google_client_secret="gmail-client-secret" if configured else "",
        gmail_redirect_uri="http://testserver/gmail/callback" if configured else "",
        gmail_token_encryption_key=(_ENCRYPTION_KEY if configured else ""),
    )


def _gmail_identity_session(engine, *, email: str = "operator@example.com"):
    with UnitOfWork(engine) as uow:
        user = AppUser(
            email=email,
            role="user",
            status="approved",
            google_subject="google-subject-1",
            google_issuer="https://accounts.google.com",
        )
        uow.session.add(user)
        uow.session.flush()
        user_id = int(user.id)
        created = WebSessionService(uow.session).create(user_id)
        uow.commit()
        return user_id, created


def _connect_gmail(
    engine,
    user_id: int,
    *,
    email: str = "operator@example.com",
    google_subject: str = "google-subject-1",
) -> None:
    with UnitOfWork(engine) as uow:
        uow.session.add(
            GmailOAuthCredential(
                app_user_id=user_id,
                authorized_email=email,
                google_subject=google_subject,
                encrypted_refresh_token=Fernet(_ENCRYPTION_KEY.encode("ascii")).encrypt(
                    b"refresh-token"
                ),
                granted_scopes=[GMAIL_COMPOSE_SCOPE],
            )
        )
        uow.commit()


def _seed_policy(engine) -> int:
    with UnitOfWork(engine) as uow:
        today = business_time.today()
        policy = Policy(
            policy_number="COI-GMAIL-1",
            insured_name="Ada Lovelace",
            business_name="Analytical Engines LLC",
            carrier_name="Example Mutual",
            underwriter_name="Example UW",
            naic_number="12345",
            policy_type="commercial_auto",
            status="active",
            premium="$1,000.00",
            insured_address="1 Analytical Way",
            insured_city="London",
            insured_state_code="EN",
            insured_zip="EC1A",
            effective_date=today - timedelta(days=30),
            expiration_date=today + timedelta(days=335),
            updated_at=datetime(2026, 7, 15, 12, 0),
        )
        policy.vehicles.append(Vehicle(year=2024, make="Volvo", model="VNL", vin="1" * 17))
        policy.coverages.append(
            Coverage(coverage_code="AUTO_LIAB_CSL", combined_single_limit=1000000)
        )
        uow.session.add(policy)
        uow.session.flush()
        seed_policy_master_term_and_baseline(uow.session, policy)
        policy_id = int(policy.id)
        uow.commit()
        return policy_id


def _write_holders(path: Path) -> None:
    path.write_text(
        """
[
  {
    "name": "Acme Logistics",
    "address": "100 Dock St",
    "city": "Seattle",
    "state": "WA",
    "zip": "98101",
    "email": "coi@acme.example"
  }
]
""".strip(),
        encoding="utf-8",
    )


def _patch_holders(monkeypatch, holders: Path) -> None:
    monkeypatch.setattr("core.application.coi_query.DEFAULT_HOLDERS_PATH", holders)
    monkeypatch.setattr("core.application.coi_composition.DEFAULT_HOLDERS_PATH", holders)


class _FakeGenerator:
    def generate_coi(self, policy_data, holder_data, desc_font_size=8):
        return b"%PDF-1.4\n%fake-coi\ntrailer\n%%EOF"


def _patch_generator(monkeypatch) -> None:
    monkeypatch.setattr(
        "core.application.coi_composition.COIGenerator",
        lambda *args, **kwargs: _FakeGenerator(),
    )


def _patch_gmail_transport(monkeypatch, *, draft_id: str = "draft-1", message_id: str = "msg-1"):
    """Bypass real Google token refresh + Gmail API calls end-to-end."""

    def fake_refresh(self, app_user_id, *, credentials_info):
        return credentials_info

    monkeypatch.setattr(
        gmail_credentials_module.GmailCredentialService,
        "refresh_credentials",
        fake_refresh,
    )

    def fake_create_gmail_draft(**kwargs):
        return {"id": draft_id, "message": {"id": message_id}}

    monkeypatch.setattr(operations_module, "create_gmail_draft", fake_create_gmail_draft)
    monkeypatch.setattr(operations_module, "ensure_gmail_credentials", lambda info: info)
    monkeypatch.setattr(operations_module, "build_gmail_service", lambda info: object())


def _generate_single_coi_job(client, session, policy_id: int) -> str:
    workspace = client.get(f"/coi/create?policy_id={policy_id}&holder=Acme%20Logistics&mode=single")
    assert workspace.status_code == 200
    idem = re.search(r'name="idempotency_key" value="([^"]+)"', workspace.text)
    assert idem is not None

    generated = client.post(
        "/coi/create/generate",
        data={
            "_csrf": session.csrf_token,
            "policy_id": str(policy_id),
            "holder": "Acme Logistics",
            "mode": "single",
            "coi_type": "Certificate Holder",
            "idempotency_key": idem.group(1),
        },
        headers={"X-CSRF-Token": session.csrf_token},
        follow_redirects=False,
    )
    assert generated.status_code == 303
    location = generated.headers["location"]
    assert location.startswith("/coi/create?")
    match = re.search(r"[?&]job=([^&]+)", location)
    assert match is not None
    return f"/coi/create/jobs/{match.group(1)}"


def _setup(monkeypatch, tmp_path, db_name: str):
    db_path = tmp_path / db_name
    holders = tmp_path / "holders.json"
    _write_holders(holders)
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    _patch_holders(monkeypatch, holders)
    _patch_generator(monkeypatch)
    engine = init_db(str(db_path))
    user_id, session = _gmail_identity_session(engine)
    policy_id = _seed_policy(engine)
    return engine, user_id, session, policy_id


def test_gmail_draft_created_from_succeeded_job(monkeypatch, tmp_path):
    engine, user_id, session, policy_id = _setup(monkeypatch, tmp_path, "coi-gmail-create.db")
    _connect_gmail(engine, user_id)
    _patch_gmail_transport(monkeypatch)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        job_url = _generate_single_coi_job(client, session, policy_id)

        response = client.post(
            f"{job_url}/gmail-draft",
            data={
                "_csrf": session.csrf_token,
                "recipient": "holder@example.com",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )

    assert response.status_code == 200
    assert "Draft created" in response.text
    assert "holder@example.com" in response.text

    with UnitOfWork(engine) as uow:
        operations = uow.session.query(COIEmailOperation).filter_by(policy_id=policy_id).all()
        assert len(operations) == 1
        assert operations[0].status == "succeeded"
        assert operations[0].provider_url


def test_create_page_draft_button_generates_pdf_and_drafts_email(monkeypatch, tmp_path):
    engine, user_id, session, policy_id = _setup(monkeypatch, tmp_path, "coi-gmail-direct-draft.db")
    _connect_gmail(engine, user_id)
    _patch_gmail_transport(monkeypatch)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        workspace = client.get(
            f"/coi/create?policy_id={policy_id}&holder=Acme%20Logistics&mode=single"
        )
        idem = re.search(r'name="idempotency_key" value="([^"]+)"', workspace.text)
        assert idem is not None
        assert "Generate PDF" not in workspace.text
        assert 'name="delivery_action" value="draft"' in workspace.text

        response = client.post(
            "/coi/create/generate",
            data={
                "_csrf": session.csrf_token,
                "policy_id": str(policy_id),
                "holder": "Acme Logistics",
                "holder_email": "holder@example.com",
                "mode": "single",
                "coi_type": "Certificate Holder",
                "idempotency_key": idem.group(1),
                "delivery_action": "draft",
            },
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )

        assert response.status_code == 200
        assert "<html" in response.text
        assert "Draft created" in response.text
        assert "Open in Gmail" in response.text
        assert "authuser=operator@example.com#inbox?compose=msg-1" in response.text
        assert "gmail-draft-open.js" not in response.text
        assert "Download PDF" in response.text

    with UnitOfWork(engine) as uow:
        operations = uow.session.query(COIEmailOperation).filter_by(policy_id=policy_id).all()
        assert len(operations) == 1
        assert operations[0].status == "succeeded"
        interests = uow.session.query(AdditionalInterest).filter_by(policy_id=policy_id).all()
        assert len(interests) == 1
        assert interests[0].name == "Acme Logistics"
        assert interests[0].interest_type == "Certificate Holder"


def test_gmail_draft_replay_is_idempotent(monkeypatch, tmp_path):
    engine, user_id, session, policy_id = _setup(monkeypatch, tmp_path, "coi-gmail-idem.db")
    _connect_gmail(engine, user_id)
    _patch_gmail_transport(monkeypatch)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        job_url = _generate_single_coi_job(client, session, policy_id)

        for _ in range(2):
            response = client.post(
                f"{job_url}/gmail-draft",
                data={
                    "_csrf": session.csrf_token,
                    "recipient": "holder@example.com",
                },
                headers={"X-CSRF-Token": session.csrf_token},
            )
            assert response.status_code == 200
            assert "Draft created" in response.text

    with UnitOfWork(engine) as uow:
        operations = uow.session.query(COIEmailOperation).filter_by(policy_id=policy_id).all()
        assert len(operations) == 1


def test_gmail_draft_not_connected_shows_guidance(monkeypatch, tmp_path):
    engine, _user_id, session, policy_id = _setup(
        monkeypatch, tmp_path, "coi-gmail-not-connected.db"
    )

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        job_url = _generate_single_coi_job(client, session, policy_id)

        job_page = client.get(job_url)
        assert job_page.status_code == 200
        assert "Connect Gmail" in job_page.text

        response = client.post(
            f"{job_url}/gmail-draft",
            data={
                "_csrf": session.csrf_token,
                "recipient": "holder@example.com",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )

    assert response.status_code == 200
    assert "Connect Gmail" in response.text

    with UnitOfWork(engine) as uow:
        assert uow.session.query(COIEmailOperation).count() == 0
        assert uow.session.query(AdditionalInterest).filter_by(policy_id=policy_id).count() == 0


def test_gmail_draft_provider_failure_does_not_persist_interest(monkeypatch, tmp_path):
    engine, user_id, session, policy_id = _setup(
        monkeypatch, tmp_path, "coi-gmail-provider-fail.db"
    )
    _connect_gmail(engine, user_id)

    def fake_refresh(self, app_user_id, *, credentials_info):
        return credentials_info

    monkeypatch.setattr(
        gmail_credentials_module.GmailCredentialService,
        "refresh_credentials",
        fake_refresh,
    )

    def fail_create_gmail_draft(**kwargs):
        from core.gmail_service import GmailDraftError

        raise GmailDraftError("provider rejected draft")

    monkeypatch.setattr(operations_module, "create_gmail_draft", fail_create_gmail_draft)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        job_url = _generate_single_coi_job(client, session, policy_id)
        response = client.post(
            f"{job_url}/gmail-draft",
            data={
                "_csrf": session.csrf_token,
                "recipient": "holder@example.com",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )

    assert response.status_code == 200
    with UnitOfWork(engine) as uow:
        operations = uow.session.query(COIEmailOperation).filter_by(policy_id=policy_id).all()
        assert len(operations) == 1
        assert operations[0].status == "failed"
        assert uow.session.query(AdditionalInterest).filter_by(policy_id=policy_id).count() == 0


def test_gmail_draft_failure_renders_job_page_with_error(monkeypatch, tmp_path):
    _engine, _user_id, session, policy_id = _setup(
        monkeypatch, tmp_path, "coi-gmail-create-error.db"
    )

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        job_url = _generate_single_coi_job(client, session, policy_id)

        response = client.post(
            f"{job_url}/gmail-draft",
            data={
                "_csrf": session.csrf_token,
                "recipient": "holder@example.com",
            },
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert response.status_code == 200
        assert "<html" in response.text
        assert 'role="alert"' in response.text
        assert "notice-error" in response.text
        assert "data-gmail-draft-url" not in response.text
        assert "Connect Gmail" in response.text
        assert "Download PDF" in response.text


def test_gmail_draft_requires_csrf(monkeypatch, tmp_path):
    engine, user_id, session, policy_id = _setup(monkeypatch, tmp_path, "coi-gmail-csrf.db")
    _connect_gmail(engine, user_id)
    _patch_gmail_transport(monkeypatch)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        job_url = _generate_single_coi_job(client, session, policy_id)

        response = client.post(
            f"{job_url}/gmail-draft",
            data={
                "_csrf": "bad-token",
                "recipient": "holder@example.com",
            },
            follow_redirects=False,
        )

    assert response.status_code == 403
    with UnitOfWork(engine) as uow:
        assert uow.session.query(COIEmailOperation).count() == 0


def test_create_page_exposes_gmail_base_url_only_when_connected(monkeypatch, tmp_path):
    engine, user_id, session, _policy_id = _setup(monkeypatch, tmp_path, "coi-gmail-meta.db")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        disconnected = client.get("/coi/create")
        _connect_gmail(engine, user_id)
        client.app.state.shell_status_cache.invalidate_gmail(user_id)
        connected = client.get("/coi/create")

    assert disconnected.status_code == 200
    assert 'name="coi-gmail-base-url"' not in disconnected.text
    assert connected.status_code == 200
    assert (
        '<meta name="coi-gmail-base-url" '
        'content="https://mail.google.com/mail/?authuser=operator%40example.com">'
    ) in connected.text
    # Previous-draft history is no longer rendered; the current draft panel is enough.
    assert "Previous drafts for this holder" not in connected.text
