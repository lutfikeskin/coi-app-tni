from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from core.application.web_sessions import WebSessionService
from core.database import AppUser, Policy, Vehicle, init_db
from core.platform.unit_of_work import UnitOfWork
from modules.coi.holders import append_coi_holder
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter
from web.settings import WebSettings


def _settings() -> WebSettings:
    return WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
        react_enabled_workflows=("foundation", "create-coi"),
    )


def _authenticated_client(monkeypatch, tmp_path, *, holders_path: Path):
    db_path = tmp_path / "api-coi.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setattr("core.application.coi_query.DEFAULT_HOLDERS_PATH", holders_path)
    monkeypatch.setattr("core.application.coi_composition.DEFAULT_HOLDERS_PATH", holders_path)
    engine = init_db(str(db_path))
    with UnitOfWork(engine) as uow:
        user = AppUser(email="coi-api@example.com", role="operator", status="approved")
        uow.session.add(user)
        uow.session.flush()
        created = WebSessionService(uow.session).create(int(user.id))
        today = date.today()
        policy = Policy(
            policy_number="COI-API-1",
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
    app = create_app(_settings(), rate_limiter=MemoryRateLimiter())
    return app, created, policy_id, engine


def test_coi_workspace_requires_authentication(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "api-coi-anon.db"))
    with TestClient(create_app()) as client:
        response = client.get("/api/v1/coi/workspace")
    assert response.status_code == 401
    assert response.json()["error_code"] == "auth.unauthorized"


def test_coi_workspace_compose_refresh_and_validate(monkeypatch, tmp_path):
    holders_path = tmp_path / "holders.json"
    append_coi_holder(
        holders_path,
        name="Acme Logistics",
        address="100 Dock St",
        city="Chicago",
        state="IL",
        zip_code="60601",
        email="risk@acme.example",
    )
    app, session, policy_id, _ = _authenticated_client(
        monkeypatch,
        tmp_path,
        holders_path=holders_path,
    )

    with TestClient(app) as client:
        client.cookies.set("coi_session", session.raw_token)
        workspace = client.get(
            "/api/v1/coi/workspace",
            params={"policy_id": policy_id, "holder": ["Acme Logistics"], "mode": "single"},
        )
        assert workspace.status_code == 200
        data = workspace.json()["data"]
        assert data["selected_policy_id"] == policy_id
        assert data["selected_holder_names"] == ["Acme Logistics"]
        assert data["policy"]["policy_number"] == "COI-API-1"
        assert data["compose"] is not None
        assert data["compose"]["insured_name"]
        assert "$2,000,000" in data["gl_limits_options"] or "Custom" in data["gl_limits_options"]

        search = client.get("/api/v1/coi/holders/search", params={"query": "Acme"})
        assert search.status_code == 200
        assert search.json()["data"]["match_count"] >= 1

        compose = data["compose"]
        refresh = client.post(
            "/api/v1/coi/compose/refresh",
            headers={"X-CSRF-Token": session.csrf_token},
            json={
                "policy_id": policy_id,
                "mode": "single",
                "coi_type": "Additional Insured",
                "holders": ["Acme Logistics"],
                "coverage": {
                    "has_general_liability": compose["has_general_liability"],
                    "gl_limits_preset": compose["gl_limits_preset"],
                    "has_auto_liability": compose["has_auto_liability"],
                    "liability_limit": compose["liability_limit"],
                    "has_cargo": compose["has_cargo"],
                    "cargo_limit": compose["cargo_limit"],
                    "cargo_deductible": compose["cargo_deductible"],
                    "has_reefer": compose["has_reefer"],
                    "reefer_limit": compose["reefer_limit"],
                    "reefer_deductible": compose["reefer_deductible"],
                    "comp_deductible": compose["comp_deductible"],
                    "coll_deductible": compose["coll_deductible"],
                },
                "description": "Custom operations text",
                "description_dirty": True,
                "insured_name": compose["insured_name"],
                "holder_name": "Acme Logistics",
            },
        )
        assert refresh.status_code == 200
        assert refresh.json()["data"]["compose"]["description"] == "Custom operations text"
        assert refresh.json()["data"]["compose"]["description_dirty"] is True

        validated = client.post(
            "/api/v1/coi/validate",
            headers={"X-CSRF-Token": session.csrf_token},
            json={
                "policy_id": policy_id,
                "coi_type": "Additional Insured",
                "holders": ["Acme Logistics"],
                "coverage": {
                    "has_general_liability": True,
                    "gl_limits_preset": compose["gl_limits_preset"],
                    "has_auto_liability": True,
                    "liability_limit": compose["liability_limit"] or "1,000,000",
                    "has_cargo": False,
                    "has_reefer": False,
                },
                "description": "Validated operations",
                "insured_name": compose["insured_name"] or "Ada Lovelace",
                "holder_name": "Acme Logistics",
                "holder_address": "100 Dock St",
                "holder_city": "Chicago",
                "holder_state": "IL",
                "holder_zip": "60601",
            },
        )
        assert validated.status_code == 200
        assert "ok" in validated.json()["data"]
        assert isinstance(validated.json()["data"]["errors"], list)


def test_shell_maps_create_coi_when_react_workflow_enabled(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "api-coi-shell.db"))
    engine = init_db(str(tmp_path / "api-coi-shell.db"))
    with UnitOfWork(engine) as uow:
        user = AppUser(email="shell-coi@example.com", role="admin", status="approved")
        uow.session.add(user)
        uow.session.flush()
        created = WebSessionService(uow.session).create(int(user.id))
        uow.commit()

    enabled = WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
        react_enabled_workflows=("foundation", "create-coi"),
    )
    with TestClient(create_app(enabled, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", created.raw_token)
        response = client.get("/api/v1/shell")

    item = next(
        entry for entry in response.json()["data"]["navigation"] if entry["key"] == "create-coi"
    )
    assert item["href"] == "/app/coi/create"
