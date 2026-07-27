from __future__ import annotations

from datetime import date, datetime, timedelta

from fastapi.testclient import TestClient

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
        react_enabled_workflows=("foundation", "dashboard"),
    )


def _seed(engine, *, role: str = "operator"):
    today = date.today()
    with UnitOfWork(engine) as uow:
        user = AppUser(email=f"{role}@example.com", role=role, status="approved")
        uow.session.add(user)
        uow.session.flush()
        session = WebSessionService(uow.session).create(int(user.id))
        policies: list[Policy] = []
        for index in range(12):
            policies.append(
                Policy(
                    policy_number=f"DASH-SOON-{index:02d}",
                    insured_name=f"Soon Freight {index:02d}",
                    carrier_name="Northstar Mutual" if index < 8 else None,
                    premium="$100.00",
                    expiration_date=today + timedelta(days=index + 1),
                    updated_at=datetime(2026, 7, 20, 9, index),
                )
            )
        policies.extend(
            [
                Policy(
                    policy_number="DASH-LATER-1",
                    insured_name="Later Freight One",
                    carrier_name="Harbor Insurance",
                    premium="$200",
                    expiration_date=today + timedelta(days=40),
                ),
                Policy(
                    policy_number="DASH-LATER-2",
                    insured_name="Later Freight Two",
                    carrier_name="Harbor Insurance",
                    premium="$300",
                    expiration_date=today + timedelta(days=50),
                ),
                Policy(
                    policy_number="DASH-ACTIVE",
                    insured_name="Long Haul Logistics",
                    carrier_name="Northstar Mutual",
                    premium="$500",
                    expiration_date=today + timedelta(days=300),
                ),
            ]
        )
        uow.session.add_all(policies)
        uow.session.flush()
        uow.session.add(Vehicle(policy_id=policies[0].id, vin="1M8GDM9AXKP042788"))
        first_policy_id = int(policies[0].id)
        uow.commit()
    return session, first_policy_id


def test_dashboard_api_requires_authentication(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "dashboard-api-auth.db"))
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        for path in (
            "/api/v1/dashboard/metrics",
            "/api/v1/dashboard/expirations",
            "/api/v1/dashboard/analytics",
            "/api/v1/dashboard/activity",
            "/api/v1/dashboard/policy-lookup?query=test",
        ):
            response = client.get(path)
            assert response.status_code == 401
            assert response.json()["error_code"] == "auth.unauthorized"


def test_unapproved_dashboard_session_is_not_authenticated(monkeypatch, tmp_path):
    db_path = tmp_path / "dashboard-api-forbidden.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session, _ = _seed(engine, role="pending")
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.get("/api/v1/dashboard/metrics")
    assert response.status_code == 401
    assert response.json()["error_code"] == "auth.unauthorized"


def test_dashboard_api_returns_bounded_typed_regions(monkeypatch, tmp_path):
    db_path = tmp_path / "dashboard-api.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session, first_policy_id = _seed(engine)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        metrics = client.get("/api/v1/dashboard/metrics")
        expirations = client.get("/api/v1/dashboard/expirations")
        analytics = client.get("/api/v1/dashboard/analytics")
        activity = client.get("/api/v1/dashboard/activity")
        lookup = client.get("/api/v1/dashboard/policy-lookup?query=Soon%20Freight")
        empty_lookup = client.get("/api/v1/dashboard/policy-lookup?query=%20%20")
        detail = client.get(f"/database/policies/{first_policy_id}?back=/app/dashboard")

    assert metrics.status_code == 200
    assert metrics.json()["data"] | {"refreshed_at": None} == {
        "total_policies": 15,
        "active_policies": 15,
        "total_vehicles": 1,
        "total_premium": 2200.0,
        "expiring_soon_count": 12,
        "refreshed_at": None,
    }
    expiration_data = expirations.json()["data"]
    assert expiration_data["within_30_days"]["total_items"] == 12
    assert len(expiration_data["within_30_days"]["items"]) == 10
    assert expiration_data["within_30_days"]["items"][0]["policy_number"] == "DASH-SOON-00"
    assert expiration_data["days_31_to_60"]["total_items"] == 2
    assert len(analytics.json()["data"]["carrier_distribution"]) <= 8
    assert len(analytics.json()["data"]["expiration_timeline"]) == 6
    assert len(activity.json()["data"]["items"]) == 5
    assert lookup.json()["data"]["total_items"] == 12
    assert len(lookup.json()["data"]["items"]) == 10
    assert empty_lookup.json()["data"] == {"query": "", "total_items": 0, "items": []}
    assert 'href="/app/dashboard"' in detail.text


def test_openapi_describes_dashboard_regions(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "dashboard-api-openapi.db"))
    schema = create_app(_settings()).openapi()
    for path in (
        "/api/v1/dashboard/metrics",
        "/api/v1/dashboard/expirations",
        "/api/v1/dashboard/analytics",
        "/api/v1/dashboard/activity",
        "/api/v1/dashboard/policy-lookup",
    ):
        assert schema["paths"][path]["get"]["responses"]["200"]
