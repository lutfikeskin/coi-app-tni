from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import ClassVar
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient

from core import business_time
from core.application.web_sessions import WebSessionService
from core.database import AdditionalInterest, AppUser, AuditEvent, Driver, Policy, Vehicle, init_db
from core.platform.unit_of_work import UnitOfWork
from modules.coi.holders import load_coi_holders
from tests.baseline_fixtures import seed_policy_master_term_and_baseline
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


def _job_url_from_create_redirect(location: str) -> str:
    """Map /coi/create?...&job=<uuid>&download=1 redirects to the durable job URL."""
    assert location.startswith("/coi/create?")
    match = re.search(r"[?&]job=([^&]+)", location)
    assert match is not None, f"expected job= in redirect location: {location}"
    assert "download=1" in location
    return f"/coi/create/jobs/{match.group(1)}"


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


def _seed_policy(engine, *, tenant_id: int = 1, with_vehicle: bool = True) -> int:
    with UnitOfWork(engine) as uow:
        today = business_time.today()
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
        if with_vehicle:
            policy.vehicles.append(Vehicle(year=2024, make="Volvo", model="VNL", vin="1" * 17))
        uow.session.add(policy)
        uow.session.flush()
        seed_policy_master_term_and_baseline(uow.session, policy, tenant_id=tenant_id)
        policy_id = int(policy.id)
        uow.commit()
        return policy_id


def _first_vehicle_id(engine, policy_id: int) -> int:
    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, policy_id)
        assert policy is not None
        assert policy.vehicles
        return int(policy.vehicles[0].id)


class _CapturingGenerator:
    """Fake generator that records the payload/holder passed by composition."""

    calls: ClassVar[list[tuple[dict, dict]]] = []

    def generate_coi(self, policy_data, holder_data, desc_font_size=8):
        _CapturingGenerator.calls.append((dict(policy_data), dict(holder_data)))
        return b"%PDF-1.4\n%fake-coi\ntrailer\n%%EOF"


def _patch_capturing_generator(monkeypatch) -> None:
    _CapturingGenerator.calls = []
    monkeypatch.setattr(
        "core.application.coi_composition.COIGenerator",
        lambda *args, **kwargs: _CapturingGenerator(),
    )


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


def _write_many_holders(path: Path, *, count: int = 30) -> tuple[str, ...]:
    names = tuple(f"Holder {index:02d}" for index in range(count))
    path.write_text(
        json.dumps(
            [
                {
                    "name": name,
                    "address": f"{index} Market Street",
                    "city": "Seattle",
                    "state": "WA",
                    "zip": f"98{index:03d}",
                    "email": f"holder{index:02d}@example.com",
                }
                for index, name in enumerate(names)
            ],
            indent=2,
        ),
        encoding="utf-8",
    )
    return names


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
        assert "Create COI" in page.text
        assert "Step 1 of 3" in page.text
        assert "Choose a policy" in page.text
        assert "Generation mode" in page.text
        # Wave 4: mode toggle uses aria-current="page" (separate URLs).
        assert 'aria-current="page">Single' in page.text
        assert 'id="create-coi-query"' in page.text
        assert (
            'aria-label="Search by policy number, insured name, VIN, or Additional Interest"'
            in page.text
        )
        assert "data-combobox" in page.text
        assert 'id="coi-holder-query"' in page.text
        assert "Acme Logistics" in page.text
        assert "Generate PDF" in page.text or "generate" in page.text.lower()
        assert "Wave 4" not in page.text
        assert "Find a customer" not in page.text
        # Recent policies are listed even before the operator types a query.
        assert "COI-WEB-1" in page.text
        assert 'class="coi-combobox-option' in page.text
        for marker in FORBIDDEN_MARKERS:
            assert marker not in page.text

        deep = client.get(f"/coi/create?policy_id={policy_id}")
        assert deep.status_code == 200
        assert "COI-WEB-1" in deep.text
        assert "Ada Lovelace" in deep.text
        assert "Analytical Engines LLC" in deep.text or "Example Mutual" in deep.text
        assert "Policy selected" not in deep.text
        assert "Certificate options" not in deep.text
        assert "Clear" in deep.text
        assert "Certificate Holder Details" in deep.text
        assert "COI Type" in deep.text
        assert 'class="coi-type-hint"' in deep.text
        assert 'class="create-coi-split' in deep.text
        assert 'id="create-coi-preview-panel"' in deep.text
        assert "No drivers recorded for this policy." not in deep.text
        assert 'id="create-coi-drivers-heading"' not in deep.text
        # Editors appear as soon as an eligible policy is selected (holder optional).
        assert "Insured Details" in deep.text
        assert "Coverages to Include" in deep.text
        assert "Operations Description" in deep.text
        assert 'id="create-coi-operations-section"' in deep.text
        assert 'hx-trigger="load' not in deep.text

        single_coverage = client.get(
            f"/coi/create?policy_id={policy_id}&holder=Acme%20Logistics&mode=single"
        )
        assert single_coverage.status_code == 200
        assert 'id="coi-holder-query"' in single_coverage.text
        # Wave 3: selection surfaces in the overlay value, never the placeholder.
        assert 'placeholder="Type a holder name' in single_coverage.text
        assert 'id="holder-name-overlay"' in single_coverage.text
        assert 'id="coi-selected-holder"' in single_coverage.text
        assert "Selected holder:" in single_coverage.text
        assert "100 Dock St" in single_coverage.text
        assert 'value="Acme Logistics"' in single_coverage.text
        assert "Coverages to Include" in single_coverage.text
        assert "General Liability" in single_coverage.text
        # Vehicles picker is Lienholder-only (matches Streamlit).
        assert 'id="create-coi-lienholder-vehicles"' in single_coverage.text
        assert "Vehicles covered by Loss Payee clause" not in single_coverage.text
        assert 'name="vehicle_id"' not in single_coverage.text
        assert "Vehicle selection for Lienholder remains in Streamlit" not in single_coverage.text
        assert "Custom" in single_coverage.text
        assert 'name="gl_occurrence_limit"' in single_coverage.text
        assert 'type="radio"' in single_coverage.text
        assert "Additional Insured" in single_coverage.text
        assert 'type="range"' in single_coverage.text
        assert (
            "Preview &amp; deliver" in single_coverage.text
            or "Preview & deliver" in single_coverage.text
        )
        assert "Step 2 of 3" in single_coverage.text
        assert "Step 3 of 3" in single_coverage.text
        assert "Custom GL and Gmail drafts remain in Streamlit" not in single_coverage.text
        assert "Holder fields (this certificate)" in single_coverage.text
        assert 'hx-trigger="load' in single_coverage.text
        assert (
            "Select a holder and insured to view the certificate preview." in single_coverage.text
        )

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
        assert "Create COI" not in htmx.text or "Select" in htmx.text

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
        assert ("Selected" in composed.text) or ("Remove" in composed.text)
        assert "Acme Logistics" in composed.text
        assert 'class="primary-button">Bulk</a>' in composed.text or ">Bulk</a>" in composed.text
        assert "Generate ZIP" in composed.text


def test_create_coi_htmx_select_swaps_workspace(monkeypatch, tmp_path):
    db_path = tmp_path / "coi-htmx-select.db"
    holders = tmp_path / "holders.json"
    _write_holders(holders)
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    _patch_holders(monkeypatch, holders)
    engine = init_db(str(db_path))
    session = _session(engine)
    policy_id = _seed_policy(engine)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        hx_headers = {
            "X-CSRF-Token": session.csrf_token,
            "HX-Request": "true",
        }

        selected = client.post(
            "/coi/create/select-policy",
            data={
                "_csrf": session.csrf_token,
                "policy_id": str(policy_id),
                "mode": "single",
            },
            headers=hx_headers,
            follow_redirects=False,
        )
        assert selected.status_code == 200
        assert selected.headers.get("HX-Push-Url", "").startswith("/coi/create?")
        assert f"policy_id={policy_id}" in selected.headers["HX-Push-Url"]
        assert 'id="create-coi-workspace"' in selected.text
        assert "Certificate Holder Details" in selected.text
        assert "Create Certificate of Insurance" not in selected.text
        assert "TNI Ops Platform" not in selected.text

        holder = client.post(
            "/coi/create/select-holder",
            data={
                "_csrf": session.csrf_token,
                "holder": "Acme Logistics",
                "policy_id": str(policy_id),
                "mode": "single",
            },
            headers=hx_headers,
            follow_redirects=False,
        )
        assert holder.status_code == 200
        push_url = holder.headers.get("HX-Push-Url", "")
        assert f"policy_id={policy_id}" in push_url
        assert "holder=Acme+Logistics" in push_url or "holder=Acme%20Logistics" in push_url
        assert 'id="create-coi-workspace"' in holder.text
        assert 'id="coi-selected-holder"' in holder.text
        assert "Selected holder:" in holder.text
        assert "Acme Logistics" in holder.text
        assert "100 Dock St" in holder.text
        assert "Create Certificate of Insurance" not in holder.text

        bulk = client.post(
            "/coi/create/select-holder",
            data={
                "_csrf": session.csrf_token,
                "holder": "Acme Logistics",
                "policy_id": str(policy_id),
                "mode": "bulk",
            },
            headers=hx_headers,
            follow_redirects=False,
        )
        assert bulk.status_code == 200
        assert "mode=bulk" in bulk.headers.get("HX-Push-Url", "")
        assert 'id="coi-selected-holder"' not in bulk.text
        assert "Selected holders" in bulk.text


def test_select_holder_keeps_policy_from_htmx_current_url(monkeypatch, tmp_path):
    db_path = tmp_path / "coi-holder-url.db"
    holders = tmp_path / "holders.json"
    _write_holders(holders)
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    _patch_holders(monkeypatch, holders)
    engine = init_db(str(db_path))
    session = _session(engine)
    policy_id = _seed_policy(engine)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        hx_headers = {
            "X-CSRF-Token": session.csrf_token,
            "HX-Request": "true",
            "HX-Current-URL": (
                f"http://testserver/coi/create?policy_id={policy_id}&holder=Beta+Brokers"
            ),
        }

        holder = client.post(
            "/coi/create/select-holder",
            data={
                "_csrf": session.csrf_token,
                "holder": "Acme Logistics",
                "policy_id": "",
                "mode": "single",
            },
            headers=hx_headers,
            follow_redirects=False,
        )
        assert holder.status_code == 200
        push_url = holder.headers.get("HX-Push-Url", "")
        assert f"policy_id={policy_id}" in push_url
        assert "holder=Acme+Logistics" in push_url or "holder=Acme%20Logistics" in push_url
        assert 'id="create-coi-workspace"' in holder.text
        assert "Selected policy:" in holder.text
        assert "COI-WEB-1" in holder.text
        assert "Selected holder:" in holder.text
        assert "Acme Logistics" in holder.text

        search = client.get(
            "/coi/create/holder-search",
            params={"query": "Acme", "policy_id": ""},
            headers={
                "HX-Request": "true",
                "HX-Current-URL": f"http://testserver/coi/create?policy_id={policy_id}",
            },
        )
        assert search.status_code == 200
        assert f'name="policy_id" value="{policy_id}"' in search.text
        assert "<strong>Acme Logistics</strong>" in search.text

        lost = client.post(
            "/coi/create/select-holder",
            data={
                "_csrf": session.csrf_token,
                "holder": "Acme Logistics",
                "policy_id": "",
                "mode": "single",
            },
            headers={
                "X-CSRF-Token": session.csrf_token,
                "HX-Request": "true",
            },
            follow_redirects=False,
        )
        assert lost.status_code == 200
        assert "policy_id=" not in lost.headers.get("HX-Push-Url", "")
        assert "Select an eligible policy to compose a certificate." in lost.text


def test_select_policy_keeps_holder_from_htmx_current_url(monkeypatch, tmp_path):
    db_path = tmp_path / "coi-policy-url.db"
    holders = tmp_path / "holders.json"
    _write_holders(holders)
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    _patch_holders(monkeypatch, holders)
    engine = init_db(str(db_path))
    session = _session(engine)
    policy_id = _seed_policy(engine)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        selected = client.post(
            "/coi/create/select-policy",
            data={
                "_csrf": session.csrf_token,
                "policy_id": str(policy_id),
                "mode": "single",
            },
            headers={
                "X-CSRF-Token": session.csrf_token,
                "HX-Request": "true",
                "HX-Current-URL": ("http://testserver/coi/create?holder=Acme+Logistics"),
            },
            follow_redirects=False,
        )
        assert selected.status_code == 200
        push_url = selected.headers.get("HX-Push-Url", "")
        assert f"policy_id={policy_id}" in push_url
        assert "holder=Acme+Logistics" in push_url or "holder=Acme%20Logistics" in push_url
        assert "Selected holder:" in selected.text
        assert "Acme Logistics" in selected.text


def test_document_select_policy_htmx_swaps_workspace(monkeypatch, tmp_path):
    db_path = tmp_path / "document-htmx-select.db"
    holders = tmp_path / "holders.json"
    _write_holders(holders)
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    _patch_holders(monkeypatch, holders)
    engine = init_db(str(db_path))
    session = _session(engine)
    policy_id = _seed_policy(engine)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        hx_headers = {
            "X-CSRF-Token": session.csrf_token,
            "HX-Request": "true",
        }

        for path, workspace_id, page_heading in (
            (
                "/cancellation/create/select-policy",
                "create-cancellation-workspace",
                "Create Cancellation",
            ),
            (
                "/no-loss/create/select-policy",
                "create-no-loss-workspace",
                "Create No Loss Statement",
            ),
        ):
            full = client.post(
                path,
                data={"_csrf": session.csrf_token, "policy_id": str(policy_id)},
                headers={"X-CSRF-Token": session.csrf_token},
                follow_redirects=False,
            )
            assert full.status_code == 303
            assert f"policy_id={policy_id}" in full.headers["location"]

            hx = client.post(
                path,
                data={"_csrf": session.csrf_token, "policy_id": str(policy_id)},
                headers=hx_headers,
                follow_redirects=False,
            )
            assert hx.status_code == 200
            assert f'id="{workspace_id}"' in hx.text
            assert f"policy_id={policy_id}" in hx.headers.get("HX-Push-Url", "")
            assert page_heading not in hx.text
            assert "TNI Ops Platform" not in hx.text
            assert "Selected policy:" in hx.text
            assert "COI-WEB-1" in hx.text


def test_document_htmx_history_restore_returns_full_page(monkeypatch, tmp_path):
    db_path = tmp_path / "document-htmx-history.db"
    holders = tmp_path / "holders.json"
    _write_holders(holders)
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    _patch_holders(monkeypatch, holders)
    engine = init_db(str(db_path))
    session = _session(engine)
    policy_id = _seed_policy(engine)

    restore_headers = {
        "HX-Request": "true",
        "HX-History-Restore-Request": "true",
    }
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)

        coi = client.get(
            f"/coi/create?policy_id={policy_id}",
            headers=restore_headers,
        )
        assert coi.status_code == 200
        assert "Create Certificate of Insurance" in coi.text
        assert "TNI Ops Platform" in coi.text
        assert 'id="create-coi-workspace"' in coi.text

        fragment = client.get(
            f"/coi/create?policy_id={policy_id}",
            headers={"HX-Request": "true"},
        )
        assert fragment.status_code == 200
        assert "Create Certificate of Insurance" not in fragment.text
        assert "TNI Ops Platform" not in fragment.text
        assert 'id="create-coi-workspace"' in fragment.text

        for path, heading, workspace_id in (
            (
                f"/cancellation/create?policy_id={policy_id}",
                "Create Cancellation",
                "create-cancellation-workspace",
            ),
            (
                f"/no-loss/create?policy_id={policy_id}",
                "Create No Loss Statement",
                "create-no-loss-workspace",
            ),
        ):
            restored = client.get(path, headers=restore_headers)
            assert restored.status_code == 200
            assert heading in restored.text
            assert "TNI Ops Platform" in restored.text
            assert f'id="{workspace_id}"' in restored.text

            swapped = client.get(path, headers={"HX-Request": "true"})
            assert swapped.status_code == 200
            assert heading not in swapped.text
            assert "TNI Ops Platform" not in swapped.text
            assert f'id="{workspace_id}"' in swapped.text


def test_create_coi_does_not_render_persisted_drivers(monkeypatch, tmp_path):
    db_path = tmp_path / "coi-drivers.db"
    holders = tmp_path / "holders.json"
    _write_holders(holders)
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    _patch_holders(monkeypatch, holders)
    engine = init_db(str(db_path))
    session = _session(engine)
    policy_id = _seed_policy(engine)
    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, policy_id)
        assert policy is not None
        policy.drivers.extend(
            [
                Driver(
                    full_name="Grace Hopper",
                    license_number="WA-100",
                    is_excluded=False,
                ),
                Driver(
                    full_name="Alan Turing",
                    license_number=None,
                    is_excluded=True,
                ),
            ]
        )
        uow.commit()

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get(f"/coi/create?policy_id={policy_id}")

    assert page.status_code == 200
    assert "Grace Hopper" not in page.text
    assert "License WA-100" not in page.text
    assert "Alan Turing" not in page.text
    assert 'id="create-coi-drivers-heading"' not in page.text
    assert "No drivers recorded for this policy." not in page.text
    assert "manually entered" not in page.text.lower()
    assert "extracted driver" not in page.text.lower()


def test_bulk_holder_search_is_bounded_and_incremental(monkeypatch, tmp_path):
    db_path = tmp_path / "coi-holder-search.db"
    holders = tmp_path / "holders.json"
    names = _write_many_holders(holders)
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    _patch_holders(monkeypatch, holders)
    engine = init_db(str(db_path))
    session = _session(engine)
    policy_id = _seed_policy(engine)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get(f"/coi/create?policy_id={policy_id}&mode=bulk")
        assert page.status_code == 200
        # Shared selection form plus one form per bounded search result.
        assert page.text.count('hx-post="/coi/create/select-holder"') == 11
        assert "Showing 10 of 30 matches" in page.text
        assert names[0] in page.text
        assert names[-1] not in page.text

        results = client.get(
            "/coi/create/holder-search",
            params=[
                ("query", names[-1]),
                ("selected_holder", names[0]),
                ("policy_id", str(policy_id)),
                ("mode", "bulk"),
            ],
            headers={"HX-Request": "true"},
        )
        assert results.status_code == 200
        assert f"<strong>{names[-1]}</strong>" in results.text
        assert f"<strong>{names[0]}</strong>" not in results.text
        assert "1 matching holder" in results.text

        no_match = client.get(
            "/coi/create/holder-search",
            params={"query": "not-a-real-holder", "mode": "bulk"},
            headers={"HX-Request": "true"},
        )
        assert no_match.status_code == 200
        assert "No holders match" in no_match.text


def test_bulk_holder_selection_rejects_holder_26(monkeypatch, tmp_path):
    db_path = tmp_path / "coi-holder-limit.db"
    holders = tmp_path / "holders.json"
    names = _write_many_holders(holders)
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    _patch_holders(monkeypatch, holders)
    engine = init_db(str(db_path))
    session = _session(engine)
    policy_id = _seed_policy(engine)

    content = urlencode(
        [
            ("_csrf", session.csrf_token),
            ("policy_id", str(policy_id)),
            ("mode", "bulk"),
            *(("selected_holder", name) for name in names[:25]),
            ("holder", names[25]),
        ]
    )
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.post(
            "/coi/create/select-holder",
            content=content,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "X-CSRF-Token": session.csrf_token,
            },
        )

    assert response.status_code == 400
    assert response.json()["error_code"] == "validation.failed"
    assert "limited to 25 holders" in response.json()["message"]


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
        assert "Generate PDF" not in workspace.text
        assert "Gmail Draft" in workspace.text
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
        create_url = generated.headers["location"]
        job_url = _job_url_from_create_redirect(create_url)

        create_page = client.get(create_url)
        assert create_page.status_code == 200
        assert "Certificate generated" in create_page.text
        assert "Download PDF" in create_page.text
        assert "Gmail Draft" in create_page.text
        assert "Connect Gmail" in create_page.text or "Gmail" in create_page.text
        assert "data-coi-auto-download" in create_page.text
        assert "Ada Lovelace" in create_page.text
        assert "Acme Logistics" in create_page.text
        for marker in FORBIDDEN_MARKERS:
            assert marker not in create_page.text
        assert "%PDF" not in create_page.text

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

        with UnitOfWork(engine) as uow:
            interests = uow.session.query(AdditionalInterest).filter_by(policy_id=policy_id).all()
            assert len(interests) == 1
            assert interests[0].name == "Acme Logistics"
            assert interests[0].interest_type == "Certificate Holder"
            assert "100 Dock St" in (interests[0].address or "")
            recorded = (
                uow.session.query(AuditEvent)
                .filter_by(action="coi.additional_interest_recorded")
                .all()
            )
            assert len(recorded) == 1

        # Second download is idempotent for the same holder.
        replay_download = client.get(f"{job_url}/artifact")
        assert replay_download.status_code == 200
        with UnitOfWork(engine) as uow:
            assert (
                uow.session.query(AdditionalInterest).filter_by(policy_id=policy_id).count()
            ) == 1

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
        assert _job_url_from_create_redirect(replay.headers["location"]) == job_url


def test_document_create_pages_select_the_recent_policy_without_generating(monkeypatch, tmp_path):
    from core.database import DocumentFingerprintRecord, LetterPreview

    db_path = tmp_path / "recent-document-preview.db"
    holders = tmp_path / "holders.json"
    _write_holders(holders)
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    _patch_holders(monkeypatch, holders)
    engine = init_db(str(db_path))
    session = _session(engine)
    policy_id = _seed_policy(engine)

    def written() -> tuple[int, int, int]:
        with UnitOfWork(engine) as uow:
            return (
                uow.session.query(LetterPreview).count(),
                uow.session.query(DocumentFingerprintRecord).count(),
                uow.session.query(AuditEvent)
                .filter(AuditEvent.action.in_(("no_loss.generated", "cancellation.generated")))
                .count(),
            )

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)

        for path, form_id, artifact_prefix in (
            ("/no-loss/create", "create-no-loss-form", "/no-loss/create/artifact/"),
            ("/cancellation/create", "create-cancellation-form", "/cancellation/create/artifact/"),
        ):
            # Opening the page, with or without a policy id, or as an HTMX
            # swap, only reads: a cross-site link cannot make it write.
            for url, headers in (
                (path, {}),
                (f"{path}?policy_id={policy_id}", {}),
                (f"{path}?policy_id={policy_id}", {"HX-Request": "true"}),
            ):
                page = client.get(url, headers=headers)
                assert page.status_code == 200
                assert f'name="policy_id" value="{policy_id}"' in page.text
                assert "/artifact/" not in page.text
                assert "Download PDF" not in page.text
                assert f'form="{form_id}"' in page.text
                assert 'hx-trigger="submit, change delay:600ms' in page.text
            assert written() == (0, 0, 0)

            # Selecting a policy is a POST, but it still only renders the form.
            selected = client.post(
                path + "/select-policy",
                data={"_csrf": session.csrf_token, "policy_id": str(policy_id)},
                headers={"X-CSRF-Token": session.csrf_token, "HX-Request": "true"},
            )
            assert selected.status_code == 200
            assert "/artifact/" not in selected.text
            assert written() == (0, 0, 0)

        for path, artifact_prefix in (
            ("/no-loss/create", "/no-loss/create/artifact/"),
            ("/cancellation/create", "/cancellation/create/artifact/"),
        ):
            # Choosing Preview posts the form (prefilled from the policy) with
            # its CSRF token.
            generated = client.post(
                path + "/preview",
                data={
                    "_csrf": session.csrf_token,
                    "policy_id": str(policy_id),
                    "insured_name": "Acme Freight LLC",
                },
                headers={"X-CSRF-Token": session.csrf_token, "HX-Request": "true"},
            )
            assert generated.status_code == 200
            assert "Download PDF" in generated.text
            preview_match = re.search(r'src="([^"]+/artifact/[^"]+)"', generated.text)
            assert preview_match is not None
            assert preview_match.group(1).startswith(artifact_prefix)
            preview = client.get(preview_match.group(1))
            assert preview.status_code == 200
            assert preview.content.startswith(b"%PDF")
            assert preview.headers["content-type"].startswith("application/pdf")
        assert written() == (2, 2, 2)


def test_create_coi_generate_with_coverage_overrides(monkeypatch, tmp_path):
    db_path = tmp_path / "coi-coverage-gen.db"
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
        assert "Coverages and operations" in workspace.text or "General Liability" in workspace.text
        assert "Operations description" in workspace.text

        content = urlencode(
            [
                ("_csrf", session.csrf_token),
                ("policy_id", str(policy_id)),
                ("holder", "Acme Logistics"),
                ("mode", "single"),
                ("coi_type", "Certificate Holder"),
                ("idempotency_key", "coverage-gen-1"),
                ("has_general_liability", "on"),
                ("gl_limits_preset", "$1,000,000"),
                ("has_auto_liability", "on"),
                ("liability_limit", "$1,000,000"),
                (
                    "description",
                    "Radius of Operation: Unlimited\nCoverage test description",
                ),
            ]
        )
        generated = client.post(
            "/coi/create/generate",
            content=content,
            headers={
                "X-CSRF-Token": session.csrf_token,
                "Content-Type": "application/x-www-form-urlencoded",
            },
            follow_redirects=False,
        )
        assert generated.status_code == 303
        job_url = _job_url_from_create_redirect(generated.headers["location"])

        job_page = client.get(generated.headers["location"])
        assert job_page.status_code == 200
        assert "Certificate generated" in job_page.text
        assert "Download PDF" in job_page.text
        # Description is composition input, not echoed as raw secrets on the job page.
        assert "api_key" not in job_page.text.lower()
        for marker in FORBIDDEN_MARKERS:
            assert marker not in job_page.text

        download = client.get(f"{job_url}/artifact")
        assert download.status_code == 200
        assert download.content.startswith(b"%PDF")


def test_create_coi_generate_with_custom_gl(monkeypatch, tmp_path):
    from core.database import Job

    db_path = tmp_path / "coi-custom-gl.db"
    holders = tmp_path / "holders.json"
    _write_holders(holders)
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    _patch_holders(monkeypatch, holders)
    _patch_generator(monkeypatch)
    engine = init_db(str(db_path))
    session = _session(engine)
    policy_id = _seed_policy(engine)

    custom_fields = [
        ("gl_occurrence_limit", "$750,000"),
        ("gl_fire_damage_limit", "$50,000"),
        ("gl_med_exp_limit", "$10,000"),
        ("gl_personal_adv_limit", "$750,000"),
        ("gl_general_aggregate", "$1,500,000"),
        ("gl_products_aggregate", "$1,500,000"),
    ]

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        content = urlencode(
            [
                ("_csrf", session.csrf_token),
                ("policy_id", str(policy_id)),
                ("holder", "Acme Logistics"),
                ("mode", "single"),
                ("coi_type", "Certificate Holder"),
                ("idempotency_key", "custom-gl-ok-1"),
                ("has_general_liability", "on"),
                ("gl_limits_preset", "Custom"),
                *custom_fields,
            ]
        )
        generated = client.post(
            "/coi/create/generate",
            content=content,
            headers={
                "X-CSRF-Token": session.csrf_token,
                "Content-Type": "application/x-www-form-urlencoded",
            },
            follow_redirects=False,
        )
        assert generated.status_code == 303
        job_url = _job_url_from_create_redirect(generated.headers["location"])

        download = client.get(f"{job_url}/artifact")
        assert download.status_code == 200
        assert download.content.startswith(b"%PDF")

        with UnitOfWork(engine) as uow:
            job = uow.session.query(Job).one()
            request = job.request_json or {}
            assert request.get("gl_limits_preset") == "Custom"
        assert request.get("gl_occurrence_limit") == "$750,000"
        assert request.get("gl_general_aggregate") == "$1,500,000"


def test_create_coi_custom_gl_requires_all_fields(monkeypatch, tmp_path):
    db_path = tmp_path / "coi-custom-gl-empty.db"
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
        content = urlencode(
            [
                ("_csrf", session.csrf_token),
                ("policy_id", str(policy_id)),
                ("holder", "Acme Logistics"),
                ("mode", "single"),
                ("coi_type", "Certificate Holder"),
                ("idempotency_key", "custom-gl-bad-1"),
                ("has_general_liability", "on"),
                ("gl_limits_preset", "Custom"),
                ("gl_occurrence_limit", "$750,000"),
                ("gl_fire_damage_limit", ""),
                ("gl_med_exp_limit", "$10,000"),
                ("gl_personal_adv_limit", "$750,000"),
                ("gl_general_aggregate", "$1,500,000"),
                ("gl_products_aggregate", "$1,500,000"),
            ]
        )
        response = client.post(
            "/coi/create/generate",
            content=content,
            headers={
                "X-CSRF-Token": session.csrf_token,
                "Content-Type": "application/x-www-form-urlencoded",
            },
        )
        assert response.status_code == 422
        assert "custom" in response.text.lower() or "required" in response.text.lower()
        assert "/coi/create/jobs/" not in response.text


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
        job_url = _job_url_from_create_redirect(generated.headers["location"])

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


@pytest.mark.parametrize("failed_holder", [None, "Acme Logistics", "all"])
def test_create_coi_bulk_zip_generate_and_download(monkeypatch, tmp_path, failed_holder):
    import io
    import zipfile

    db_path = tmp_path / "coi-bulk.db"
    holders = tmp_path / "holders.json"
    _write_holders(holders)
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    _patch_holders(monkeypatch, holders)

    class Generator(_FakeGenerator):
        def generate_coi(self, policy_data, holder_data, desc_font_size=8):
            if failed_holder == "all" or holder_data["name"] == failed_holder:
                return b""
            return super().generate_coi(policy_data, holder_data, desc_font_size)

    monkeypatch.setattr("core.application.coi_composition.COIGenerator", lambda: Generator())
    engine = init_db(str(db_path))
    session = _session(engine)
    policy_id = _seed_policy(engine)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        workspace = client.get(
            f"/coi/create?policy_id={policy_id}"
            "&holder=Acme%20Logistics&holder=Beta%20Brokers&mode=bulk"
        )
        assert workspace.status_code == 200
        assert "Generate ZIP" in workspace.text
        assert "Selected 2 holders" in workspace.text
        idem = re.search(r'name="idempotency_key" value="([^"]+)"', workspace.text)
        assert idem is not None

        generated = client.post(
            "/coi/create/generate",
            content=urlencode(
                [
                    ("_csrf", session.csrf_token),
                    ("policy_id", str(policy_id)),
                    ("holder", "Acme Logistics"),
                    ("holder", "Beta Brokers"),
                    ("mode", "bulk"),
                    ("coi_type", "Certificate Holder"),
                    ("idempotency_key", idem.group(1)),
                    ("delivery_action", "download" if failed_holder else ""),
                ]
            ),
            headers={
                "X-CSRF-Token": session.csrf_token,
                "Content-Type": "application/x-www-form-urlencoded",
            },
            follow_redirects=False,
        )
        if failed_holder == "all":
            assert generated.status_code == 422
            with UnitOfWork(engine) as uow:
                assert (
                    uow.session.query(AdditionalInterest).filter_by(policy_id=policy_id).count()
                    == 0
                )
            return
        assert generated.status_code == 303
        create_url = generated.headers["location"]
        job_url = _job_url_from_create_redirect(create_url)

        job_page = client.get(create_url)
        assert job_page.status_code == 200
        assert "Certificate package generated" in job_page.text
        assert "Download ZIP" in job_page.text
        assert "Acme Logistics" in job_page.text
        assert "Beta Brokers" in job_page.text
        for marker in FORBIDDEN_MARKERS:
            assert marker not in job_page.text

        preview = client.get(f"{job_url}/preview")
        assert preview.status_code == 404

        download = client.get(f"{job_url}/artifact")
        assert download.status_code == 200
        assert "attachment" in download.headers.get("content-disposition", "")
        assert "application/zip" in (download.headers.get("content-type") or "")
        assert "private, no-store" in download.headers.get("cache-control", "")
        with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
            names = archive.namelist()
            assert len(names) == (1 if failed_holder else 2)
            assert any("Acme Logistics" in name for name in names) == (failed_holder is None)
            assert any("Beta Brokers" in name for name in names)
            for name in names:
                assert archive.read(name).startswith(b"%PDF")
        with UnitOfWork(engine) as uow:
            expected = {"Beta Brokers"} if failed_holder else {"Acme Logistics", "Beta Brokers"}
            assert {
                row.name
                for row in uow.session.query(AdditionalInterest).filter_by(policy_id=policy_id)
            } == expected


def test_create_coi_bulk_toggle_holder_selection(monkeypatch, tmp_path):
    db_path = tmp_path / "coi-bulk-toggle.db"
    holders = tmp_path / "holders.json"
    _write_holders(holders)
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    _patch_holders(monkeypatch, holders)
    engine = init_db(str(db_path))
    session = _session(engine)
    policy_id = _seed_policy(engine)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        added = client.post(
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
        assert added.status_code == 303
        assert "holder=Acme" in added.headers["location"]

        removed = client.post(
            "/coi/create/select-holder",
            content=urlencode(
                [
                    ("_csrf", session.csrf_token),
                    ("holder", "Acme Logistics"),
                    ("selected_holder", "Acme Logistics"),
                    ("policy_id", str(policy_id)),
                    ("mode", "bulk"),
                ]
            ),
            headers={
                "X-CSRF-Token": session.csrf_token,
                "Content-Type": "application/x-www-form-urlencoded",
            },
            follow_redirects=False,
        )
        assert removed.status_code == 303
        location = removed.headers["location"]
        assert "holder=" not in location


def test_create_coi_bulk_selected_holders_scroll_and_clear_all(monkeypatch, tmp_path):
    db_path = tmp_path / "coi-bulk-clear.db"
    holders = tmp_path / "holders.json"
    _write_holders(holders)
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    _patch_holders(monkeypatch, holders)
    engine = init_db(str(db_path))
    session = _session(engine)
    policy_id = _seed_policy(engine)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get(
            f"/coi/create?policy_id={policy_id}&mode=bulk&holder=Acme%20Logistics&holder=Beta%20Brokers"
        )
        assert page.status_code == 200
        assert 'class="coi-selected-holders-scroll"' in page.text
        assert 'class="coi-selected-holders-header"' in page.text
        assert 'class="coi-reset-link coi-clear-holders"' in page.text
        assert '>Clear all<span class="visually-hidden"> holders</span></a>' in page.text
        assert f'href="/coi/create?policy_id={policy_id}&amp;mode=bulk"' in page.text or (
            f'href="/coi/create?policy_id={policy_id}&mode=bulk"' in page.text
        )
        # Clear-all target must keep policy/mode and drop holder query params.
        clear_match = re.search(
            r'href="(/coi/create\?[^"]*)"[^>]*>Clear all(?:<span[^>]*>[^<]*</span>)?</a>',
            page.text,
        )
        assert clear_match is not None
        clear_href = clear_match.group(1).replace("&amp;", "&")
        assert f"policy_id={policy_id}" in clear_href
        assert "mode=bulk" in clear_href
        assert "holder=" not in clear_href

        cleared = client.get(clear_href)
        assert cleared.status_code == 200
        assert 'name="selected_holder"' not in cleared.text
        assert "Acme Logistics</span>" not in cleared.text
        assert "No holders selected. Search below to build the batch." in cleared.text
        assert 'id="coi-holder-query"' in cleared.text
        assert ">Clear all</a>" not in cleared.text


def test_create_coi_lienholder_requires_vehicle(monkeypatch, tmp_path):
    db_path = tmp_path / "coi-lienholder-empty.db"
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
        response = client.post(
            "/coi/create/generate",
            data={
                "_csrf": session.csrf_token,
                "policy_id": str(policy_id),
                "holder": "Acme Logistics",
                "mode": "single",
                "coi_type": "Lienholder",
                "idempotency_key": "lienholder-empty-1",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert response.status_code == 422
        assert "selected vehicle" in response.text.lower()
        assert "/coi/create/jobs/" not in response.text


def test_create_coi_lienholder_with_vehicle_succeeds(monkeypatch, tmp_path):
    from core.database import Job

    db_path = tmp_path / "coi-lienholder-ok.db"
    holders = tmp_path / "holders.json"
    _write_holders(holders)
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    _patch_holders(monkeypatch, holders)
    _patch_generator(monkeypatch)
    engine = init_db(str(db_path))
    session = _session(engine)
    policy_id = _seed_policy(engine)
    vehicle_id = _first_vehicle_id(engine, policy_id)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        generated = client.post(
            "/coi/create/generate",
            data={
                "_csrf": session.csrf_token,
                "policy_id": str(policy_id),
                "holder": "Acme Logistics",
                "mode": "single",
                "coi_type": "Lienholder",
                "vehicle_id": str(vehicle_id),
                "idempotency_key": "lienholder-ok-1",
            },
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert generated.status_code == 303
        job_url = _job_url_from_create_redirect(generated.headers["location"])

        download = client.get(f"{job_url}/artifact")
        assert download.status_code == 200
        assert download.content.startswith(b"%PDF")

    with UnitOfWork(engine) as uow:
        job = uow.session.query(Job).one()
        request = job.request_json or {}
        assert request.get("vehicle_ids") == [vehicle_id]
        description = str(request.get("description") or "")
        assert "Loss Payee" in description
        assert "1" * 17 in description or "Volvo" in description


def test_create_coi_rejects_foreign_vehicle_id(monkeypatch, tmp_path):
    db_path = tmp_path / "coi-vehicle-idor.db"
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
        response = client.post(
            "/coi/create/generate",
            data={
                "_csrf": session.csrf_token,
                "policy_id": str(policy_id),
                "holder": "Acme Logistics",
                "mode": "single",
                "coi_type": "Lienholder",
                "vehicle_id": "999999",
                "idempotency_key": "lienholder-foreign-1",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert response.status_code == 422
        assert "vehicle" in response.text.lower()
        assert "/coi/create/jobs/" not in response.text


def test_create_coi_insured_overlay_overrides_generated_payload(monkeypatch, tmp_path):
    db_path = tmp_path / "coi-insured-overlay.db"
    holders = tmp_path / "holders.json"
    _write_holders(holders)
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    _patch_holders(monkeypatch, holders)
    _patch_capturing_generator(monkeypatch)
    engine = init_db(str(db_path))
    session = _session(engine)
    policy_id = _seed_policy(engine)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        workspace = client.get(
            f"/coi/create?policy_id={policy_id}&holder=Acme%20Logistics&mode=single"
        )
        assert workspace.status_code == 200
        assert "Insured Details" in workspace.text
        assert 'name="insured_name"' in workspace.text
        assert 'name="carrier_name"' in workspace.text
        assert 'name="naic_number"' in workspace.text
        assert "data-coi-reset-section" in workspace.text
        assert "data-coi-reset-root" in workspace.text
        assert 'hx-target="#create-coi-operations-section"' in workspace.text
        assert 'title="Reset insured and carrier fields from the policy"' in workspace.text
        assert "Certificate options" not in workspace.text
        assert 'id="create-coi-type-radios"' in workspace.text
        assert 'hx-sync:inherited="#create-coi-generate-form:replace"' in workspace.text
        # Insured reset must not be a full-page navigation link.
        insured_block = workspace.text.split("Insured Details", 1)[1].split(
            "Coverages to Include", 1
        )[0]
        assert "data-coi-reset-section" in insured_block
        assert 'href="/coi/create' not in insured_block
        assert (
            'coi-insured-section" data-coi-reset-root' in workspace.text
            or "coi-insured-section data-coi-reset-root" in workspace.text
        )

        generated = client.post(
            "/coi/create/generate",
            data={
                "_csrf": session.csrf_token,
                "policy_id": str(policy_id),
                "holder": "Acme Logistics",
                "mode": "single",
                "coi_type": "Certificate Holder",
                "idempotency_key": "insured-overlay-1",
                "insured_name": "Overlay Insured LLC",
                "insured_address": "42 Overlay Ave",
                "insured_city": "Overlay City",
                "insured_state_code": "OV",
                "insured_zip": "00042",
                "carrier_name": "Overlay Carrier",
                "naic_number": "99999",
            },
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert generated.status_code == 303

    assert len(_CapturingGenerator.calls) == 1
    payload, _holder = _CapturingGenerator.calls[0]
    assert payload["insured_name"] == "Overlay Insured LLC"
    assert payload["insured_address"] == "42 Overlay Ave"
    assert payload["insured_city"] == "Overlay City"
    assert payload["insured_state_code"] == "OV"
    assert payload["insured_zip"] == "00042"
    assert payload["carrier_name"] == "Overlay Carrier"
    assert payload["naic_number"] == "99999"


def test_create_coi_holder_overlay_overrides_generated_holder(monkeypatch, tmp_path):
    db_path = tmp_path / "coi-holder-overlay.db"
    holders = tmp_path / "holders.json"
    _write_holders(holders)
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    _patch_holders(monkeypatch, holders)
    _patch_capturing_generator(monkeypatch)
    engine = init_db(str(db_path))
    session = _session(engine)
    policy_id = _seed_policy(engine)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        workspace = client.get(
            f"/coi/create?policy_id={policy_id}&holder=Acme%20Logistics&mode=single"
        )
        assert workspace.status_code == 200
        assert 'name="holder_name"' in workspace.text
        assert 'name="holder_email"' in workspace.text

        generated = client.post(
            "/coi/create/generate",
            data={
                "_csrf": session.csrf_token,
                "policy_id": str(policy_id),
                "holder": "Acme Logistics",
                "mode": "single",
                "coi_type": "Certificate Holder",
                "idempotency_key": "holder-overlay-1",
                "holder_address": "999 Ad-hoc Row",
                "holder_city": "Ad-hoc City",
                "holder_email": "adhoc@example.com",
            },
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert generated.status_code == 303

    assert len(_CapturingGenerator.calls) == 1
    _payload, holder = _CapturingGenerator.calls[0]
    assert holder["name"] == "Acme Logistics"
    assert holder["address"] == "999 Ad-hoc Row"
    assert holder["city"] == "Ad-hoc City"
    assert holder["email"] == "adhoc@example.com"

    with UnitOfWork(engine):
        stored = load_coi_holders(holders)
        assert stored["Acme Logistics"]["address"] == "100 Dock St"


@pytest.mark.parametrize("tenant_id", [1, 2])
def test_create_coi_add_holder_to_library(monkeypatch, tmp_path, tenant_id):
    db_path = tmp_path / "coi-add-holder.db"
    holders = tmp_path / "holders.json"
    _write_holders(holders)
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    _patch_holders(monkeypatch, holders)
    engine = init_db(str(db_path))
    session = _session(engine)
    policy_id = _seed_policy(engine, tenant_id=tenant_id)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        workspace = client.get(f"/coi/create?policy_id={policy_id}")
        assert workspace.status_code == 200
        assert "Add new holder" in workspace.text
        assert 'commandfor="add-holder-popover"' in workspace.text
        assert '<dialog id="add-holder-popover"' in workspace.text
        assert '<details class="add-holder-details"' not in workspace.text
        assert "/coi/create/holders" in workspace.text

        added = client.post(
            "/coi/create/holders",
            data={
                "_csrf": session.csrf_token,
                "name": "New Freight Partners",
                "address": "1 New Way",
                "city": "Newtown",
                "state": "NT",
                "zip": "10001",
                "email": "coi@newfreight.example",
                "policy_id": str(policy_id),
                "mode": "single",
            },
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert added.status_code == 303
        location = added.headers["location"]
        assert (
            "holder=New+Freight+Partners" in location
            or "holder=New%20Freight%20Partners" in location
        )

        composed = client.get(location)
        assert composed.status_code == 200
        assert "New Freight Partners" in composed.text
        search = client.get(
            "/coi/create/holder-search", params={"policy_id": policy_id, "query": "New Freight"}
        )
        assert search.status_code == 200
        assert "New Freight Partners" in search.text

    with UnitOfWork(engine) as uow:
        library = load_coi_holders(holders, session=uow.session, tenant_id=tenant_id)
    assert "New Freight Partners" not in load_coi_holders(holders)
    assert "New Freight Partners" in library
    assert library["New Freight Partners"]["email"] == "coi@newfreight.example"

    # A new application process must find the holder without the old container file.
    holders.write_text("[]", encoding="utf-8")
    _patch_capturing_generator(monkeypatch)
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        assert "New Freight Partners" in client.get(location).text
        generated = client.post(
            "/coi/create/generate",
            data={
                "_csrf": session.csrf_token,
                "policy_id": str(policy_id),
                "holder": "New Freight Partners",
                "idempotency_key": "persistent-holder",
            },
            follow_redirects=False,
        )
        assert generated.status_code == 303
    assert _CapturingGenerator.calls[-1][1]["email"] == "coi@newfreight.example"


def test_create_coi_lienholder_shows_comp_coll_deductibles_and_saves_them(monkeypatch, tmp_path):
    from core.database import Job

    db_path = tmp_path / "coi-comp-coll.db"
    holders = tmp_path / "holders.json"
    _write_holders(holders)
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    _patch_holders(monkeypatch, holders)
    _patch_generator(monkeypatch)
    engine = init_db(str(db_path))
    session = _session(engine)
    policy_id = _seed_policy(engine)
    vehicle_id = _first_vehicle_id(engine, policy_id)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        workspace = client.get(
            f"/coi/create?policy_id={policy_id}&holder=Acme%20Logistics"
            "&mode=single&coi_type=Certificate%20Holder"
        )
        assert workspace.status_code == 200

        generated = client.post(
            "/coi/create/generate",
            data={
                "_csrf": session.csrf_token,
                "policy_id": str(policy_id),
                "holder": "Acme Logistics",
                "mode": "single",
                "coi_type": "Lienholder",
                "vehicle_id": str(vehicle_id),
                "idempotency_key": "comp-coll-1",
                "comp_deductible": "$500",
                "coll_deductible": "$750",
            },
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert generated.status_code == 303
        job_url = _job_url_from_create_redirect(generated.headers["location"])

    with UnitOfWork(engine) as uow:
        job = uow.session.query(Job).one()
        request = job.request_json or {}
        assert request.get("comp_deductible") == "$500"
        assert request.get("coll_deductible") == "$750"
    assert job_url.startswith("/coi/create/jobs/")


def test_create_coi_reactive_compose_defaults_on_type_change(monkeypatch, tmp_path):
    db_path = tmp_path / "coi-reactive.db"
    holders = tmp_path / "holders.json"
    _write_holders(holders)
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    _patch_holders(monkeypatch, holders)
    engine = init_db(str(db_path))
    session = _session(engine)
    policy_id = _seed_policy(engine)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        reactive = client.post(
            "/coi/create/compose-defaults",
            data={
                "_csrf": session.csrf_token,
                "policy_id": str(policy_id),
                "holder": "Acme Logistics",
                "mode": "single",
                "coi_type": "Lienholder",
                "description": "Existing description",
                "description_dirty": "1",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert reactive.status_code == 200
        assert "Cargo is disabled for Lienholder" in reactive.text
        assert 'name="comp_deductible"' in reactive.text
        assert 'name="coll_deductible"' in reactive.text
        assert "Vehicles covered by Loss Payee clause" in reactive.text
        assert 'name="vehicle_id"' in reactive.text
        assert "Volvo" in reactive.text
        # Dirty description is preserved on an out-of-band operations swap.
        assert "Existing description" in reactive.text
        assert 'id="create-coi-operations-section"' in reactive.text
        assert 'hx-swap-oob="outerHTML"' in reactive.text


def test_create_coi_reset_description_recomputes_default(monkeypatch, tmp_path):
    db_path = tmp_path / "coi-reset-description.db"
    holders = tmp_path / "holders.json"
    _write_holders(holders)
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    _patch_holders(monkeypatch, holders)
    engine = init_db(str(db_path))
    session = _session(engine)
    policy_id = _seed_policy(engine)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        reactive = client.post(
            "/coi/create/compose-defaults",
            data={
                "_csrf": session.csrf_token,
                "policy_id": str(policy_id),
                "holder": "Acme Logistics",
                "mode": "single",
                "coi_type": "Certificate Holder",
                "description": "Something the operator typed",
                "description_dirty": "1",
                "reset_description": "1",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert reactive.status_code == 200
        assert "Something the operator typed" not in reactive.text
        assert 'id="create-coi-operations-section"' in reactive.text
        assert 'name="description"' in reactive.text
        assert 'data-coi-description-dirty value=""' in reactive.text


def test_create_coi_lienholder_vehicle_change_rebuilds_description(monkeypatch, tmp_path):
    db_path = tmp_path / "coi-lienholder-vehicles.db"
    holders = tmp_path / "holders.json"
    _write_holders(holders)
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    _patch_holders(monkeypatch, holders)
    engine = init_db(str(db_path))
    session = _session(engine)
    policy_id = _seed_policy(engine)
    vehicle_id = _first_vehicle_id(engine, policy_id)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        reactive = client.post(
            "/coi/create/compose-defaults",
            data={
                "_csrf": session.csrf_token,
                "policy_id": str(policy_id),
                "holder": "Acme Logistics",
                "mode": "single",
                "coi_type": "Lienholder",
                "vehicle_id": str(vehicle_id),
                "description": "",
            },
            headers={
                "X-CSRF-Token": session.csrf_token,
                "HX-Request": "true",
                "HX-Target": "create-coi-operations-section",
            },
        )
        assert reactive.status_code == 200
        assert "Loss Payee" in reactive.text
        assert "Volvo" in reactive.text
        assert "1" * 17 in reactive.text
        assert "Existing description" not in reactive.text
        assert 'id="create-coi-operations-section"' in reactive.text
        assert "Vehicles covered by Loss Payee clause" in reactive.text
        assert 'hx-swap-oob="outerHTML"' in reactive.text
        assert 'hx-sync:inherited="#create-coi-generate-form:replace"' in reactive.text


def test_create_coi_lienholder_empty_fleet_warns(monkeypatch, tmp_path):
    db_path = tmp_path / "coi-lienholder-empty-fleet.db"
    holders = tmp_path / "holders.json"
    _write_holders(holders)
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    _patch_holders(monkeypatch, holders)
    engine = init_db(str(db_path))
    session = _session(engine)
    policy_id = _seed_policy(engine, with_vehicle=False)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        reactive = client.post(
            "/coi/create/compose-defaults",
            data={
                "_csrf": session.csrf_token,
                "policy_id": str(policy_id),
                "holder": "Acme Logistics",
                "mode": "single",
                "coi_type": "Lienholder",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert reactive.status_code == 200
        assert "Vehicles covered by Loss Payee clause" in reactive.text
        assert "This policy has no vehicles to list as Loss Payee items." in reactive.text
        assert 'name="vehicle_id"' not in reactive.text


def test_create_coi_lienholder_bulk_caption_explains_holder_placeholder(monkeypatch, tmp_path):
    db_path = tmp_path / "coi-lienholder-bulk-caption.db"
    holders = tmp_path / "holders.json"
    _write_holders(holders)
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    _patch_holders(monkeypatch, holders)
    engine = init_db(str(db_path))
    session = _session(engine)
    policy_id = _seed_policy(engine)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        reactive = client.post(
            "/coi/create/compose-defaults",
            data={
                "_csrf": session.csrf_token,
                "policy_id": str(policy_id),
                "holder": "Acme Logistics",
                "mode": "bulk",
                "coi_type": "Lienholder",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert reactive.status_code == 200
        assert "Vehicles covered by Loss Payee clause" in reactive.text
        assert "[Certificate Holder Name]" in reactive.text
        assert "each company's name" in reactive.text


def test_create_coi_coverage_not_extracted_warnings(monkeypatch, tmp_path):
    db_path = tmp_path / "coi-warnings.db"
    holders = tmp_path / "holders.json"
    _write_holders(holders)
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    _patch_holders(monkeypatch, holders)
    engine = init_db(str(db_path))
    session = _session(engine)
    policy_id = _seed_policy(engine)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        # This seeded policy has no cargo/reefer limits, and its GL/Auto liability
        # booleans default True at the model level (Policy.has_general_liability /
        # has_auto_liability default=True), so only Cargo/Reefer show "not extracted"
        # hints when their toggle is off.
        baseline = client.get(
            f"/coi/create?policy_id={policy_id}&holder=Acme%20Logistics&mode=single"
        )
        assert baseline.status_code == 200
        assert "Not extracted for this policy" in baseline.text

        reactive = client.post(
            "/coi/create/compose-defaults",
            data={
                "_csrf": session.csrf_token,
                "policy_id": str(policy_id),
                "holder": "Acme Logistics",
                "mode": "single",
                "coi_type": "Certificate Holder",
                "has_cargo": "on",
                "description": "",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert reactive.status_code == 200
        assert (
            "not extracted for this policy — only enable if adding manually"
            in reactive.text.lower()
        )


def test_create_coi_live_preview_returns_pdf_fragment(monkeypatch, tmp_path):
    db_path = tmp_path / "coi-preview.db"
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
        assert 'hx-post="/coi/create/preview"' in workspace.text
        assert "Preview &amp; deliver" in workspace.text or "Preview & deliver" in workspace.text
        assert "Select a holder and insured to view the certificate preview." in workspace.text

        bad_csrf = client.post(
            "/coi/create/preview",
            data={"_csrf": "bad", "policy_id": str(policy_id), "holder": "Acme Logistics"},
            follow_redirects=False,
        )
        assert bad_csrf.status_code == 403

        preview = client.post(
            "/coi/create/preview",
            data={
                "_csrf": session.csrf_token,
                "policy_id": str(policy_id),
                "holder": "Acme Logistics",
                "mode": "single",
                "coi_type": "Certificate Holder",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert preview.status_code == 200
        assert "Draft" in preview.text or "draft" in preview.text
        assert "data-pdf-viewer" not in preview.text
        assert 'title="Draft certificate preview"' in preview.text
        for marker in FORBIDDEN_MARKERS:
            assert marker not in preview.text
        assert "%PDF" not in preview.text

        href_match = re.search(
            r'src="(/coi/create/preview/[^"]+/artifact\?v=[^"#]+)#navpanes=0"', preview.text
        )
        assert href_match is not None
        preview_href = href_match.group(1)

        artifact = client.get(preview_href)
        assert artifact.status_code == 200
        assert artifact.content.startswith(b"%PDF")
        assert "inline" in artifact.headers.get("content-disposition", "")
        assert "private, no-store" in artifact.headers.get("cache-control", "")

        assert (
            'name="delivery_action" value="download" class="primary-button">Download PDF</button>'
            in preview.text
        )
        assert "/artifact/download" not in preview.text

        changed = client.get(f"/coi/create?policy_id={policy_id}&holder=Beta%20Brokers&mode=bulk")
        assert 'title="Draft certificate preview"' not in changed.text

        # Each draft URL keeps its own PDF even when another selection renders.
        second = client.post(
            "/coi/create/preview",
            data={
                "_csrf": session.csrf_token,
                "policy_id": str(policy_id),
                "holder": "Acme Logistics",
                "mode": "single",
                "coi_type": "Additional Insured",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert second.status_code == 200
        second_href_match = re.search(
            r'src="(/coi/create/preview/[^"]+/artifact\?v=[^"#]+)#navpanes=0"', second.text
        )
        assert second_href_match is not None
        assert second_href_match.group(1) != preview_href
        assert client.get(preview_href).content == artifact.content
        maintenance = client.app.state.runtime.job_maintenance()

    from core.database import Artifact, Job

    with UnitOfWork(engine) as uow:
        preview_jobs = uow.session.query(Job).filter(Job.job_type == "coi.preview_pdf").all()
        assert len(preview_jobs) == 2
        for job in preview_jobs:
            artifact = uow.session.query(Artifact).filter(Artifact.job_id == job.id).one()
            assert artifact.expires_at is not None
            artifact.expires_at = datetime.utcnow() - timedelta(minutes=1)
        uow.commit()
    maintenance.cleanup_expired_artifacts()
    with UnitOfWork(engine) as uow:
        assert uow.session.query(Job).filter_by(job_type="coi.preview_pdf").count() == 0
        assert uow.session.query(Artifact).count() == 0


def test_create_coi_preview_recovers_selection_from_htmx_current_url(monkeypatch, tmp_path):
    db_path = tmp_path / "coi-preview-url.db"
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
        preview = client.post(
            "/coi/create/preview",
            data={
                "_csrf": session.csrf_token,
                "policy_id": "",
                "mode": "single",
                "coi_type": "Certificate Holder",
            },
            headers={
                "X-CSRF-Token": session.csrf_token,
                "HX-Current-URL": (
                    f"http://testserver/coi/create?policy_id={policy_id}&holder=Acme+Logistics"
                ),
            },
        )
        assert preview.status_code == 200
        assert 'title="Draft certificate preview"' in preview.text
        assert "Select a holder and insured" not in preview.text


def test_create_coi_live_preview_validation_error_clears_old_draft(monkeypatch, tmp_path):
    db_path = tmp_path / "coi-preview-errors.db"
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

        # No policy/holder selected yet: soft failure, no last-good preview to fall back to.
        empty = client.post(
            "/coi/create/preview",
            data={"_csrf": session.csrf_token, "policy_id": "", "holder": ""},
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert empty.status_code == 200
        assert "Select a holder and insured to view the certificate preview." in empty.text
        assert "Preview could not be updated" not in empty.text
        assert "data-pdf-viewer" not in empty.text

        good = client.post(
            "/coi/create/preview",
            data={
                "_csrf": session.csrf_token,
                "policy_id": str(policy_id),
                "holder": "Acme Logistics",
                "mode": "single",
                "coi_type": "Certificate Holder",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert good.status_code == 200
        good_href_match = re.search(
            r'src="(/coi/create/preview/[^"]+/artifact\?v=[^"#]+)#navpanes=0"', good.text
        )
        assert good_href_match is not None

        # Clearing the holder is an empty UI state, not an HTMX error response.
        # The previous PDF must be removed so its iframe cannot surface a stale error.
        cleared = client.post(
            "/coi/create/preview",
            data={
                "_csrf": session.csrf_token,
                "policy_id": str(policy_id),
                "holder": "",
                "mode": "single",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert cleared.status_code == 200
        assert "Select a holder and insured to view the certificate preview." in cleared.text
        assert 'title="Draft certificate preview"' not in cleared.text

        # Invalid current selections must never display another selection's PDF.
        invalid = client.post(
            "/coi/create/preview",
            data={
                "_csrf": session.csrf_token,
                "policy_id": str(policy_id),
                "holder": "Acme Logistics",
                "mode": "single",
                "coi_type": "Lienholder",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert invalid.status_code == 422
        assert "Preview could not be updated" in invalid.text
        assert 'title="Draft certificate preview"' not in invalid.text
        assert good_href_match.group(1) not in invalid.text


def test_coi_history_route_removed(monkeypatch, tmp_path):
    db_path = tmp_path / "coi-history-gone.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _session(init_db(str(db_path)))

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.get("/coi/history")
        assert response.status_code == 404
        nav_check = client.get("/dashboard")
        assert 'href="/coi/history"' not in nav_check.text
        assert "COI History" not in nav_check.text


def test_updated_policy_invalidates_preview_and_renders_current_drivers(monkeypatch, tmp_path):
    from core.application.policy_persistence import PolicyPersistenceService

    db_path = tmp_path / "coi-updated-preview.db"
    holders = tmp_path / "holders.json"
    _write_holders(holders)
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    _patch_holders(monkeypatch, holders)
    _patch_capturing_generator(monkeypatch)
    engine = init_db(str(db_path))
    session = _session(engine)
    policy_id = _seed_policy(engine)
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        data = {
            "_csrf": session.csrf_token,
            "policy_id": str(policy_id),
            "holder": "Acme Logistics",
        }
        first = client.post("/coi/create/preview", data=data)
        assert first.status_code == 200
        first_url = re.search(r'src="([^"#]+)#navpanes=0"', first.text).group(1)
        with UnitOfWork(engine) as uow:
            policy = uow.session.get(Policy, policy_id)
            PolicyPersistenceService(uow.session).update_driver_collection(
                policy,
                [
                    {"full_name": "Z First", "is_excluded": False},
                    {"full_name": "A Second", "is_excluded": False},
                ],
                expected_version=policy.version,
                commit=False,
            )
            uow.commit()
        page = client.get(f"/coi/create?policy_id={policy_id}&holder=Acme%20Logistics")
        assert first_url not in page.text
        assert client.get(first_url).status_code == 404
        assert client.get(first_url.split("?")[0] + "/download").status_code == 404
        second = client.post("/coi/create/preview", data=data)
        assert second.status_code == 200
        second_url = re.search(r'src="([^"#]+)#navpanes=0"', second.text).group(1)
        assert second_url != first_url
        assert "Driver List: Z First, A Second" in _CapturingGenerator.calls[-1][1]["description"]


@pytest.mark.parametrize("tenant_id", [1, 2])
@pytest.mark.parametrize("legacy", [False, True])
def test_coi_and_gmail_use_policy_tenant_holders(tmp_path, tenant_id, legacy):
    from core.application.artifact_storage import InMemoryArtifactStore
    from core.application.coi_composition import CoiCompositionService
    from core.application.coi_gmail_drafts import CoiGmailDraftService
    from core.application.errors import ApplicationValidationError
    from core.coi_draft_operations import COIDraftOperationService
    from core.database import Account, CoiHolder, Customer

    engine = init_db(str(tmp_path / "tenants.db"))
    policy_id = _seed_policy(engine, tenant_id=tenant_id)
    with UnitOfWork(engine) as uow:
        if legacy:
            policy = uow.session.get(Policy, policy_id)
            policy.policy_master_id = policy.policy_term_id = None
            policy.customer = Customer(
                full_name="Legacy Customer",
                account=Account(
                    tenant_id=tenant_id, account_type="personal", display_name="Legacy Account"
                ),
            )
        for tenant in (1, 2):
            uow.session.add(
                CoiHolder(
                    tenant_id=tenant,
                    name="Shared Holder",
                    name_key="shared holder",
                    address=f"{tenant} Test Street",
                    email=f"tenant{tenant}@example.com",
                )
            )
        uow.session.flush()
        composition = CoiCompositionService(
            uow.session,
            InMemoryArtifactStore(),
            holders_path=tmp_path / "empty.json",
            generator_factory=_CapturingGenerator,
        )
        gmail = CoiGmailDraftService(
            composition=composition,
            draft_operations=COIDraftOperationService(uow.session),
            delivery=composition.delivery,
            actor_user_id=None,
        )
        request = {"policy_id": policy_id, "holder_name": "SHARED HOLDER"}
        composition.generate_preview(**request)
        assert _CapturingGenerator.calls[-1][1]["address"] == f"{tenant_id} Test Street"
        single = composition.generate_single(**request, idempotency_key="single")
        assert (
            gmail.single_draft_state(single.job.job_uuid).default_recipient
            == f"tenant{tenant_id}@example.com"
        )
        bulk = composition.generate_bulk(
            policy_id=policy_id, holder_names=["Shared Holder"], idempotency_key="bulk"
        )
        prepared = gmail.prepare_bulk(bulk.job.job_uuid, sender_email="sender@example.com")
        operations = gmail.draft_operations.list_operations(
            policy_id=policy_id, batch_uuid=prepared.batch_uuid
        )
        assert len(operations) == 1
        assert operations[0].recipients_json == [f"tenant{tenant_id}@example.com"]
        uow.session.query(CoiHolder).filter_by(tenant_id=tenant_id).delete()
        with pytest.raises(ApplicationValidationError, match="not in the library"):
            composition.generate_preview(**request)


def test_generate_idempotency_ignores_description_line_endings(tmp_path):
    """A native CRLF post and an HTMX LF post of one form reuse the same job."""
    from core.application.artifact_storage import InMemoryArtifactStore
    from core.application.coi_composition import CoiCompositionService
    from core.database import CoiHolder

    engine = init_db(str(tmp_path / "line-endings.db"))
    policy_id = _seed_policy(engine)
    with UnitOfWork(engine) as uow:
        for name in ("Line Holder A", "Line Holder B"):
            uow.session.add(CoiHolder(tenant_id=1, name=name, name_key=name.casefold()))
        uow.session.flush()
        composition = CoiCompositionService(
            uow.session,
            InMemoryArtifactStore(),
            holders_path=tmp_path / "empty.json",
            generator_factory=_CapturingGenerator,
        )
        bulk = {"policy_id": policy_id, "holder_names": ["Line Holder A", "Line Holder B"]}
        native = composition.generate_bulk(
            **bulk, idempotency_key="bulk", description="Radius\r\nHolder clause"
        )
        htmx = composition.generate_bulk(
            **bulk, idempotency_key="bulk", description="Radius\nHolder clause"
        )
        assert htmx.job.job_uuid == native.job.job_uuid

        single = {"policy_id": policy_id, "holder_name": "Line Holder A"}
        native = composition.generate_single(
            **single, idempotency_key="single", description="Radius\r\nHolder clause"
        )
        htmx = composition.generate_single(
            **single, idempotency_key="single", description="Radius\nHolder clause"
        )
        assert htmx.job.job_uuid == native.job.job_uuid
