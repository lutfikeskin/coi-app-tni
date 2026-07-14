from __future__ import annotations

from datetime import date, datetime, timedelta
import hashlib
from pathlib import Path

from fastapi.testclient import TestClient

from core.application.web_sessions import WebSessionService
from core.database import Coverage, Driver, Policy, Vehicle, AppUser, init_db
from core.platform.unit_of_work import UnitOfWork
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter
from web.settings import WebSettings


def _settings() -> WebSettings:
    return WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
    )


def _seed(engine, *, count: int = 30):
    with UnitOfWork(engine) as uow:
        user = AppUser(email="operator@example.com", role="user", status="approved")
        uow.session.add(user)
        uow.session.flush()
        web_session = WebSessionService(uow.session).create(int(user.id))
        today = date.today()
        for index in range(count):
            policy = Policy(
                policy_number=f"TNI-{index + 1:04d}",
                insured_name=f"Fleet {index + 1} LLC",
                carrier_name="Northstar Mutual" if index % 2 == 0 else "Harbor Insurance",
                underwriter_name="Jordan Lee",
                policy_type="commercial_auto",
                effective_date=today - timedelta(days=30),
                expiration_date=today + timedelta(days=335) if index != 0 else today - timedelta(days=1),
                policy_status="active",
                status="Active",
                updated_at=datetime(2026, 1, 1) + timedelta(days=index),
            )
            if index == 1:
                policy.vehicles.append(Vehicle(year=2024, make="Volvo", model="VNL", vin="4V4NC9EH0RN000001", vehicle_type="Tractor"))
                policy.drivers.append(Driver(full_name="Taylor Morgan", is_excluded=False))
                policy.coverages.append(Coverage(type="Auto Liability", coverage_code="AUTO_LIAB", combined_single_limit=1_000_000, deductible=1_000))
            uow.session.add(policy)
        uow.commit()
        return web_session


def test_database_list_is_authenticated_and_server_paginated(monkeypatch, tmp_path):
    db_path = tmp_path / "web-database.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _seed(init_db(str(db_path)))

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        anonymous = client.get("/database/policies")
        client.cookies.set("coi_session", session.raw_token)
        first = client.get("/database/policies")
        second = client.get("/database/policies?page=2")

    assert anonymous.status_code == 401
    assert first.status_code == 200
    assert "Showing <strong>1–25</strong> of <strong>30</strong> policies" in first.text
    assert "TNI-0030" in first.text
    assert "TNI-0001" not in first.text
    assert "Showing <strong>26–30</strong>" in second.text
    assert "TNI-0001" in second.text
    assert "Page 2 of 2" in second.text


def test_database_search_filter_and_sort_are_url_backed(monkeypatch, tmp_path):
    db_path = tmp_path / "web-database-search.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _seed(init_db(str(db_path)), count=8)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        carrier = client.get("/database/policies?query=Northstar&sort=policy_number_asc")
        expired = client.get("/database/policies?status=expired")
        empty = client.get("/database/policies?query=does-not-exist")

    assert carrier.status_code == 200
    assert carrier.text.count("Northstar Mutual") == 4
    assert 'value="Northstar"' in carrier.text
    assert 'option value="policy_number_asc" selected' in carrier.text
    assert expired.status_code == 200
    assert "TNI-0001" in expired.text
    assert "Expired" in expired.text
    assert "No policies match this search" in empty.text
    assert "Clear search and filters" in empty.text


def test_htmx_request_returns_only_matching_results_fragment(monkeypatch, tmp_path):
    db_path = tmp_path / "web-database-htmx.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _seed(init_db(str(db_path)), count=30)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        full = client.get("/database/policies?query=Fleet")
        fragment = client.get("/database/policies?query=Fleet", headers={"HX-Request": "true"})

    assert full.status_code == fragment.status_code == 200
    assert '<section id="policy-results"' in fragment.text
    assert "/static/vendor/htmx/htmx-2.0.9.min.js" in full.text
    assert 'name="htmx-config" content=\'{"includeIndicatorStyles": false}\'' in full.text
    assert 'rel="icon" href="http://testserver/static/favicon.svg"' in full.text
    assert "/static/js/app.js" in full.text
    assert 'hx-trigger="submit, input changed delay:350ms' in full.text
    assert "<html" not in fragment.text
    assert "Application navigation" not in fragment.text
    assert "TNI-0030" in full.text and "TNI-0030" in fragment.text
    assert 'hx-target="#policy-results"' in fragment.text


def test_policy_detail_is_detached_and_read_only(monkeypatch, tmp_path):
    db_path = tmp_path / "web-policy-detail.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=3)
    with UnitOfWork(engine) as uow:
        policy_id = int(uow.session.query(Policy).filter_by(policy_number="TNI-0002").one().id)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        detail = client.get(f"/database/policies/{policy_id}")
        missing = client.get("/database/policies/999999")

    assert detail.status_code == 200
    assert "TNI-0002" in detail.text
    assert "Auto Liability" in detail.text
    assert "$1,000,000" in detail.text
    assert "2024 Volvo VNL" in detail.text
    assert "Taylor Morgan" in detail.text
    assert "Read-only migration slice" in detail.text
    assert missing.status_code == 404
    assert missing.json()["error_code"] == "policy.not_found"


def test_pinned_htmx_asset_is_served_locally(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "web-htmx-asset.db"))
    asset = Path("web/static/vendor/htmx/htmx-2.0.9.min.js")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        response = client.get("/static/vendor/htmx/htmx-2.0.9.min.js")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/javascript")
    assert hashlib.sha256(asset.read_bytes()).hexdigest() == "57d9191515339922bd1356d7b2d80b1ee3b29f1b3a2c65a078bb8b2e8fd9ae5f"


def test_database_alias_redirects_to_canonical_policy_workspace(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "web-database-alias.db"))

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        response = client.get("/database", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/database/policies"
