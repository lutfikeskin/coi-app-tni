from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from core.application.web_sessions import WebSessionService
from core.database import AppUser, Policy, Vehicle, init_db
from core.platform.unit_of_work import UnitOfWork
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter
from web.settings import WebSettings

FORBIDDEN_MARKERS = (
    "raw_model",
    "api_key",
    "GEMINI_API_KEY",
    "webhook",
    "storage_key",
)


def _settings() -> WebSettings:
    return WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
    )


def _session(engine, *, role: str = "user", email: str = "operator@example.com"):
    with UnitOfWork(engine) as uow:
        user = AppUser(email=email, role=role, status="approved")
        uow.session.add(user)
        uow.session.flush()
        created = WebSessionService(uow.session).create(int(user.id))
        uow.commit()
        return created


def _seed_policy(engine) -> int:
    with UnitOfWork(engine) as uow:
        today = date.today()
        policy = Policy(
            policy_number="COI-WEB-1",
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
        uow.session.add(policy)
        uow.session.flush()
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
  },
  {
    "name": "Beta Brokers",
    "address": "200 Market Ave",
    "city": "Portland",
    "state": "OR",
    "zip": "97201",
    "email": ""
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


def test_create_coi_shell_replaces_placeholder(monkeypatch, tmp_path):
    db_path = tmp_path / "coi-shell.db"
    holders = tmp_path / "holders.json"
    _write_holders(holders)
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    _patch_holders(monkeypatch, holders)
    engine = init_db(str(db_path))
    session = _session(engine)
    policy_id = _seed_policy(engine)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get("/coi/create")
        assert page.status_code == 200
        assert "Not yet migrated" not in page.text
        assert "Certificate composition" in page.text
        assert "Find a policy" in page.text
        assert "Acme Logistics" in page.text
        assert "Generate PDF" in page.text or "generate" in page.text.lower()
        for marker in FORBIDDEN_MARKERS:
            assert marker not in page.text

        deep = client.get(f"/coi/create?policy_id={policy_id}")
        assert deep.status_code == 200
        assert "COI-WEB-1" in deep.text
        assert "Ada Lovelace" in deep.text
        assert "Analytical Engines LLC" in deep.text
        assert "Example Mutual" in deep.text
        assert "Selected policy" in deep.text

        missing = client.get("/coi/create?policy_id=999999")
        assert missing.status_code == 200
        assert "not found" in missing.text.lower()

        search = client.get("/coi/create?query=COI-WEB")
        assert search.status_code == 200
        assert "COI-WEB-1" in search.text
        assert "Select" in search.text

        htmx = client.get(
            "/coi/create/search?query=COI-WEB",
            headers={"HX-Request": "true"},
        )
        assert htmx.status_code == 200
        assert "COI-WEB-1" in htmx.text
        assert "Certificate composition" not in htmx.text

        bad_csrf = client.post(
            "/coi/create/select-policy",
            data={"_csrf": "bad", "policy_id": str(policy_id)},
            follow_redirects=False,
        )
        assert bad_csrf.status_code == 403

        selected = client.post(
            "/coi/create/select-policy",
            data={
                "_csrf": session.csrf_token,
                "policy_id": str(policy_id),
                "mode": "single",
            },
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert selected.status_code == 303
        assert f"policy_id={policy_id}" in selected.headers["location"]

        holder = client.post(
            "/coi/create/select-holder",
            data={
                "_csrf": session.csrf_token,
                "holder": "Acme Logistics",
                "policy_id": str(policy_id),
                "mode": "bulk",
            },
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert holder.status_code == 303
        location = holder.headers["location"]
        assert f"policy_id={policy_id}" in location
        assert "holder=Acme+Logistics" in location or "holder=Acme%20Logistics" in location
        assert "mode=bulk" in location

        composed = client.get(location)
        assert composed.status_code == 200
        assert "Selected" in composed.text
        assert "Acme Logistics" in composed.text
        assert 'class="primary-button">Bulk</a>' in composed.text or ">Bulk</a>" in composed.text
        assert "Bulk ZIP generation remains in Streamlit" in composed.text


def test_create_coi_generate_preview_and_download(monkeypatch, tmp_path):
    db_path = tmp_path / "coi-gen.db"
    holders = tmp_path / "holders.json"
    _write_holders(holders)
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    _patch_holders(monkeypatch, holders)
    _patch_generator(monkeypatch)
    engine = init_db(str(db_path))
    session = _session(engine)
    policy_id = _seed_policy(engine)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        workspace = client.get(
            f"/coi/create?policy_id={policy_id}&holder=Acme%20Logistics&mode=single"
        )
        assert workspace.status_code == 200
        assert "Generate PDF" in workspace.text
        idem = re.search(r'name="idempotency_key" value="([^"]+)"', workspace.text)
        assert idem is not None

        bad_csrf = client.post(
            "/coi/create/generate",
            data={
                "_csrf": "bad",
                "policy_id": str(policy_id),
                "holder": "Acme Logistics",
                "idempotency_key": idem.group(1),
            },
            follow_redirects=False,
        )
        assert bad_csrf.status_code == 403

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
        job_url = generated.headers["location"]
        assert job_url.startswith("/coi/create/jobs/")

        job_page = client.get(job_url)
        assert job_page.status_code == 200
        assert "Generated certificate" in job_page.text
        assert "Download PDF" in job_page.text
        assert "Ada Lovelace" in job_page.text
        assert "Acme Logistics" in job_page.text
        for marker in FORBIDDEN_MARKERS:
            assert marker not in job_page.text
        assert "%PDF" not in job_page.text

        preview = client.get(f"{job_url}/preview")
        assert preview.status_code == 200
        assert preview.content.startswith(b"%PDF")
        assert "inline" in preview.headers.get("content-disposition", "")
        assert "private, no-store" in preview.headers.get("cache-control", "")

        download = client.get(f"{job_url}/artifact")
        assert download.status_code == 200
        assert download.content.startswith(b"%PDF")
        assert "attachment" in download.headers.get("content-disposition", "")
        assert "Ada Lovelace" in download.headers.get("content-disposition", "")

        replay = client.post(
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
        assert replay.status_code == 303
        assert replay.headers["location"] == job_url


def test_create_coi_generate_validation_errors_stay_on_page(monkeypatch, tmp_path):
    db_path = tmp_path / "coi-validate.db"
    holders = tmp_path / "holders.json"
    _write_holders(holders)
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    _patch_holders(monkeypatch, holders)
    _patch_generator(monkeypatch)
    engine = init_db(str(db_path))
    session = _session(engine)
    with UnitOfWork(engine) as uow:
        policy = Policy(
            policy_number="",
            insured_name="",
            carrier_name="",
            status="active",
            updated_at=datetime(2026, 7, 15, 12, 0),
        )
        uow.session.add(policy)
        uow.session.flush()
        policy_id = int(policy.id)
        uow.commit()

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.post(
            "/coi/create/generate",
            data={
                "_csrf": session.csrf_token,
                "policy_id": str(policy_id),
                "holder": "Acme Logistics",
                "mode": "single",
                "idempotency_key": "validate-1",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert response.status_code == 422
        assert "Validation errors" in response.text
        assert "required" in response.text.lower()
        assert "/coi/create/jobs/" not in response.text


def test_create_coi_artifact_is_owner_scoped(monkeypatch, tmp_path):
    db_path = tmp_path / "coi-idor.db"
    holders = tmp_path / "holders.json"
    _write_holders(holders)
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    _patch_holders(monkeypatch, holders)
    _patch_generator(monkeypatch)
    engine = init_db(str(db_path))
    owner = _session(engine, email="owner@example.com")
    stranger = _session(engine, email="stranger@example.com")
    policy_id = _seed_policy(engine)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", owner.raw_token)
        generated = client.post(
            "/coi/create/generate",
            data={
                "_csrf": owner.csrf_token,
                "policy_id": str(policy_id),
                "holder": "Acme Logistics",
                "mode": "single",
                "idempotency_key": "owner-gen-1",
            },
            headers={"X-CSRF-Token": owner.csrf_token},
            follow_redirects=False,
        )
        assert generated.status_code == 303
        job_url = generated.headers["location"]

        client.cookies.set("coi_session", stranger.raw_token)
        denied_page = client.get(job_url)
        assert denied_page.status_code == 404
        denied_download = client.get(f"{job_url}/artifact")
        assert denied_download.status_code == 404


def test_create_coi_requires_compose_capability(monkeypatch, tmp_path):
    db_path = tmp_path / "coi-cap.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        response = client.get("/coi/create")
    assert response.status_code == 401
