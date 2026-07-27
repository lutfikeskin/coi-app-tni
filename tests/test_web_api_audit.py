from __future__ import annotations

from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from core.application.web_sessions import WebSessionService
from core.audit import AuditActor, AuditService
from core.database import AppUser, AuditEvent, Policy, init_db
from core.platform.unit_of_work import UnitOfWork
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter
from web.settings import WebSettings


ENDPOINTS = ("/api/v1/audit/options", "/api/v1/audit/events")


def _settings() -> WebSettings:
    return WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
        react_enabled_workflows=("foundation", "audit-log"),
    )


def _seed(engine, *, role: str = "admin", count: int = 102):
    with UnitOfWork(engine) as uow:
        user = AppUser(email=f"api-audit-{role}@example.com", role=role, status="approved")
        policy = Policy(policy_number="API-AUDIT-POLICY", insured_name="Audit API Freight")
        uow.session.add_all([user, policy])
        uow.session.flush()
        policy_id = int(policy.id)
        session = WebSessionService(uow.session).create(int(user.id))
        service = AuditService(uow.session)
        now = datetime(2026, 7, 27, 12, 0)
        for index in range(count):
            service.record(
                "policy.saved" if index % 2 == 0 else "coi.generated",
                category="policy" if index % 2 == 0 else "coi",
                outcome="success" if index % 3 else "failure",
                actor=AuditActor(user_id=int(user.id), email=user.email, role=role),
                correlation_id=f"audit-correlation-{index}",
                object_type="policy",
                object_id=policy_id,
                metadata={"operation_id": f"safe-{index}", "token": "must-not-cross-api"},
                timestamp=now - timedelta(minutes=index),
                commit=False,
            )
        uow.commit()
    return session, policy_id


def test_audit_api_requires_admin_capability(monkeypatch, tmp_path):
    db_path = tmp_path / "api-audit-auth.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    operator, _ = _seed(init_db(str(db_path)), role="user", count=1)
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        for path in ENDPOINTS:
            assert client.get(path).status_code == 401
        client.cookies.set("coi_session", operator.raw_token)
        for path in ENDPOINTS:
            response = client.get(path)
            assert response.status_code == 403
            assert response.json()["error_code"] == "auth.missing_capability"


def test_audit_api_returns_bounded_sanitized_events_detail_and_export(monkeypatch, tmp_path):
    db_path = tmp_path / "api-audit.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    admin, policy_id = _seed(engine)
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", admin.raw_token)
        options = client.get("/api/v1/audit/options")
        first = client.get("/api/v1/audit/events")
        filtered = client.get("/api/v1/audit/events?action=policy.saved")
        second = client.get("/api/v1/audit/events?page=2")
        item = first.json()["data"]["items"][0]
        detail = client.get(f"/api/v1/audit/events/{item['event_uuid']}")
        export = client.get("/api/v1/audit/export?action=policy.saved")

    assert options.status_code == first.status_code == filtered.status_code == second.status_code == detail.status_code == export.status_code == 200
    assert options.json()["data"]["can_export"] is True
    first_data = first.json()["data"]
    assert first_data["page_size"] == 100
    assert first_data["total_items"] == 102
    assert first_data["total_pages"] == 2
    assert first_data["items"][0]["object_url"] == f"/database/policies/{policy_id}"
    assert "operation_id" in first_data["items"][0]["metadata"]
    assert "must-not-cross-api" not in first.text
    assert second.json()["data"]["page"] == 2
    assert filtered.json()["data"]["total_items"] == 51
    assert detail.json()["data"]["event_uuid"] == item["event_uuid"]
    assert export.headers["content-type"].startswith("text/csv")
    assert b"must-not-cross-api" not in export.content
    with UnitOfWork(engine) as uow:
        assert uow.session.query(AuditEvent).filter_by(action="audit.exported").count() == 1


def test_audit_api_validates_filters_and_reports_retained_out_events(monkeypatch, tmp_path):
    db_path = tmp_path / "api-audit-invalid.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    admin, _ = _seed(init_db(str(db_path)), count=1)
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", admin.raw_token)
        invalid = client.get("/api/v1/audit/events?action=unknown.action")
        reversed_dates = client.get("/api/v1/audit/events?start_date=2026-07-28&end_date=2026-07-27")
        missing = client.get("/api/v1/audit/events/missing-event")

    assert invalid.status_code == reversed_dates.status_code == 400
    assert invalid.json()["error_code"] == "validation.failed"
    assert missing.status_code == 404
    assert missing.json()["error_code"] == "resource.not_found"


def test_openapi_describes_audit_regions(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "api-audit-openapi.db"))
    schema = create_app(_settings()).openapi()
    for path in ("/api/v1/audit/options", "/api/v1/audit/events", "/api/v1/audit/events/{event_uuid}"):
        assert schema["paths"][path]["get"]["responses"]["200"]
