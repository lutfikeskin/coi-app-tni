from __future__ import annotations

from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from core import business_time
from core.application.web_sessions import WebSessionService
from core.database import AppUser, Policy, Vehicle, init_db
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


def _seed(engine):
    with UnitOfWork(engine) as uow:
        user = AppUser(email="operator@example.com", role="user", status="approved")
        uow.session.add(user)
        uow.session.flush()
        web_session = WebSessionService(uow.session).create(int(user.id))
        today = business_time.today()
        soon = Policy(
            policy_number="DASH-SOON",
            insured_name="Soon Freight LLC",
            carrier_name="Northstar Mutual",
            premium="$1,200.00",
            effective_date=today - timedelta(days=300),
            expiration_date=today + timedelta(days=10),
            updated_at=datetime(2026, 7, 12, 9, 0),
        )
        later = Policy(
            policy_number="DASH-LATER",
            insured_name="Later Logistics LLC",
            carrier_name="Harbor Insurance",
            premium="$300",
            effective_date=today - timedelta(days=300),
            expiration_date=today + timedelta(days=45),
            updated_at=datetime(2026, 7, 13, 9, 0),
        )
        active = Policy(
            policy_number="DASH-ACTIVE",
            insured_name="Active Transport LLC",
            carrier_name="Northstar Mutual",
            premium=None,
            effective_date=today - timedelta(days=30),
            expiration_date=today + timedelta(days=335),
            updated_at=datetime(2026, 7, 14, 9, 0),
        )
        active.vehicles.append(Vehicle(year=2025, make="Volvo", model="VNL"))
        uow.session.add_all([soon, later, active])
        uow.commit()
        return web_session


def test_dashboard_renders_portfolio_metrics_and_work_queues(monkeypatch, tmp_path):
    db_path = tmp_path / "web-dashboard.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _seed(init_db(str(db_path)))

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.get("/dashboard")

    assert response.status_code == 200
    assert 'class="dashboard-page"' in response.text
    assert 'class="expiration-group urgent-group"' in response.text
    assert 'class="expiration-group warning-group"' in response.text
    assert "Portfolio health" in response.text
    assert "<dd>3</dd>" in response.text
    assert "<dd>1</dd>" in response.text
    assert "<dd>$1,500</dd>" in response.text
    assert "DASH-SOON" in response.text
    assert "10 days" in response.text
    assert "DASH-LATER" in response.text
    assert "45 days" in response.text
    assert "Northstar Mutual" in response.text
    assert "Expiration timeline" in response.text
    assert "DASH-ACTIVE" in response.text


def test_dashboard_quick_lookup_is_url_backed_and_links_to_workflows(monkeypatch, tmp_path):
    db_path = tmp_path / "web-dashboard-lookup.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine)
    with UnitOfWork(engine) as uow:
        policy_id = int(uow.session.query(Policy).filter_by(policy_number="DASH-SOON").one().id)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        match = client.get("/dashboard?query=Soon%20Freight")
        empty = client.get("/dashboard?query=does-not-exist")

    assert match.status_code == 200
    assert 'value="Soon Freight"' in match.text
    assert "DASH-SOON" in match.text
    assert f"/database/policies/{policy_id}?back=/dashboard" in match.text
    assert f"/coi/create?policy_id={policy_id}" in match.text
    assert "DASH-LATER" not in match.text.split('class="lookup-results"', 1)[1]
    assert empty.status_code == 200
    assert "No policies match “does-not-exist”." in empty.text
