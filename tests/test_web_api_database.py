from __future__ import annotations

from datetime import date, datetime, timedelta

from fastapi.testclient import TestClient

from core.application.web_sessions import WebSessionService
from core.database import AppUser, Coverage, Customer, CustomerEntity, Policy, Vehicle, init_db
from core.platform.unit_of_work import UnitOfWork
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter
from web.settings import WebSettings


def _settings() -> WebSettings:
    return WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
        react_enabled_workflows=("foundation", "dashboard", "database"),
        report_sync_row_limit=100,
    )


def _seed(engine, *, role: str = "operator"):
    with UnitOfWork(engine) as uow:
        user = AppUser(email=f"{role}@example.com", role=role, status="approved")
        uow.session.add(user)
        uow.session.flush()
        web_session = WebSessionService(uow.session).create(int(user.id))
        customer = Customer(full_name="Northwind Owner", primary_email="owner@example.com")
        customer.entities.append(CustomerEntity(entity_name="Northwind Freight", entity_type="business"))
        uow.session.add(customer)
        uow.session.flush()
        today = date.today()
        policies = []
        for index in range(27):
            policy = Policy(
                customer_id=customer.id if index == 0 else None,
                policy_number=f"DB-{index + 1:03d}",
                insured_name=f"Northwind Freight {index + 1}",
                carrier_name="Northstar Mutual" if index % 2 == 0 else None,
                policy_type="commercial_auto",
                effective_date=today - timedelta(days=30),
                expiration_date=today + timedelta(days=335 - index),
                premium="$1,000.00",
                policy_status="active",
                status="Active",
                updated_at=datetime(2026, 7, 1) + timedelta(days=index),
            )
            policies.append(policy)
            uow.session.add(policy)
        uow.session.flush()
        policies[0].vehicles.append(Vehicle(year=2025, make="Volvo", model="VNL", vin="4V4NC9EH0RN000001"))
        policies[0].coverages.append(Coverage(type="Auto Liability", coverage_code="AUTO_LIAB", combined_single_limit=1_000_000))
        policy_id = int(policies[0].id)
        customer_id = int(customer.id)
        uow.commit()
    return web_session, policy_id, customer_id


def test_database_api_requires_authentication(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "database-auth.db"))
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        for path in (
            "/api/v1/database/policies",
            "/api/v1/database/policies/1",
            "/api/v1/database/customers",
            "/api/v1/database/customers/1",
            "/api/v1/database/reports",
        ):
            response = client.get(path)
            assert response.status_code == 401
            assert response.json()["error_code"] == "auth.unauthorized"


def test_database_api_returns_bounded_lists_and_detached_detail(monkeypatch, tmp_path):
    db_path = tmp_path / "database-read.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session, policy_id, customer_id = _seed(engine)
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        policies = client.get("/api/v1/database/policies?query=Northwind&sort=policy_number_asc&page_size=10")
        second_page = client.get("/api/v1/database/policies?page=2&page_size=25")
        policy = client.get(f"/api/v1/database/policies/{policy_id}")
        customers = client.get("/api/v1/database/customers?filter=all&query=Northwind")
        customer = client.get(f"/api/v1/database/customers/{customer_id}")

    assert policies.status_code == 200
    assert policies.json()["data"]["total_items"] == 27
    assert len(policies.json()["data"]["items"]) == 10
    assert policies.json()["data"]["items"][0]["policy_number"] == "DB-001"
    assert second_page.json()["data"] | {"items": []} == {
        "query": "", "status": "", "sort": "updated_desc", "page": 2,
        "page_size": 25, "total_items": 27, "total_pages": 2,
        "has_previous": True, "has_next": False, "items": [],
    }
    assert len(second_page.json()["data"]["items"]) == 2
    assert policy.status_code == 200
    assert policy.json()["data"]["id"] == policy_id
    assert policy.json()["data"]["coverages"][0]["combined_single_limit"] == 1_000_000
    assert policy.json()["data"]["vehicles"][0]["vin"] == "4V4NC9EH0RN000001"
    assert customers.json()["data"]["total_items"] == 1
    assert customer.json()["data"]["entities"][0]["name"] == "Northwind Freight"
    assert customer.json()["data"]["policies"][0]["id"] == policy_id


def test_database_reports_are_truthful_and_capability_scoped(monkeypatch, tmp_path):
    db_path = tmp_path / "database-reports.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session, _, _ = _seed(engine)
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.get("/api/v1/database/reports?days=60&query=Northwind")
        invalid = client.get("/api/v1/database/reports?days=45")
        bad_filter = client.get("/api/v1/database/policies?status=made-up")
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["days"] == 60
    assert data["query"] == "Northwind"
    assert [item["key"] for item in data["reports"]] == ["expiring", "customers", "policies", "search"]
    assert all(item["row_count"] >= 0 for item in data["reports"])
    assert data["can_export"] is True
    assert invalid.status_code == 400
    assert invalid.json()["error_code"] == "validation.failed"
    assert bad_filter.status_code == 400


def test_database_missing_resources_and_openapi_contract(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "database-missing.db"))
    engine = init_db(str(tmp_path / "database-missing.db"))
    session, _, _ = _seed(engine)
    app = create_app(_settings(), rate_limiter=MemoryRateLimiter())
    with TestClient(app) as client:
        client.cookies.set("coi_session", session.raw_token)
        assert client.get("/api/v1/database/policies/99999").status_code == 404
        assert client.get("/api/v1/database/customers/99999").status_code == 404
    schema = app.openapi()
    for path in (
        "/api/v1/database/policies", "/api/v1/database/policies/{policy_id}",
        "/api/v1/database/customers", "/api/v1/database/customers/{customer_id}",
        "/api/v1/database/reports",
    ):
        assert schema["paths"][path]["get"]["responses"]["200"]
