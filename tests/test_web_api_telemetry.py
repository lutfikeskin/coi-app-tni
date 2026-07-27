from __future__ import annotations

from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from core.application.web_sessions import WebSessionService
from core.database import ApiUsage, AppEvent, AppUser, init_db
from core.platform.unit_of_work import UnitOfWork
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter
from web.settings import WebSettings


ENDPOINTS = (
    "/api/v1/telemetry/overview",
    "/api/v1/telemetry/usage",
    "/api/v1/telemetry/incidents",
    "/api/v1/telemetry/events",
)


def _settings() -> WebSettings:
    return WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
        react_enabled_workflows=("foundation", "telemetry"),
    )


def _seed(engine, *, role: str = "admin", count: int = 30):
    with UnitOfWork(engine) as uow:
        user = AppUser(email=f"api-telemetry-{role}@example.com", role=role, status="approved")
        uow.session.add(user)
        uow.session.flush()
        session = WebSessionService(uow.session).create(int(user.id))
        now = datetime.utcnow()
        for index in range(count):
            failed = index in {0, 7}
            uow.session.add(
                AppEvent(
                    timestamp=now - timedelta(minutes=index),
                    event_name="extraction_failed" if failed else "extraction_completed",
                    category="extraction",
                    status="failure" if failed else "success",
                    correlation_id=f"event-{index}",
                    duration_ms=200 + index,
                    count_value=1,
                    message="redacted failure" if failed else None,
                    metadata_json={"provider_body": "must-not-cross-api", "local_path": "/private/file.pdf"},
                )
            )
            uow.session.add(
                ApiUsage(
                    timestamp=now - timedelta(minutes=index),
                    model_name="gemini-3.1-flash-lite",
                    input_tokens=100,
                    output_tokens=20,
                    cost=0.01,
                    status="failure" if index == 0 else "success",
                    request_type="extraction",
                    correlation_id=f"usage-{index}",
                    error_message="timeout" if index == 0 else None,
                    latency_ms=300 + index,
                )
            )
        uow.commit()
    return session


def test_telemetry_api_requires_admin_capability(monkeypatch, tmp_path):
    db_path = tmp_path / "api-telemetry-auth.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    operator = _seed(init_db(str(db_path)), role="user", count=1)
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        for path in ENDPOINTS:
            anonymous = client.get(path)
            assert anonymous.status_code == 401
            assert anonymous.json()["error_code"] == "auth.unauthorized"
        client.cookies.set("coi_session", operator.raw_token)
        for path in ENDPOINTS:
            forbidden = client.get(path)
            assert forbidden.status_code == 403
            assert forbidden.json()["error_code"] == "auth.missing_capability"


def test_telemetry_api_returns_raw_bounded_sections_without_private_metadata(monkeypatch, tmp_path):
    db_path = tmp_path / "api-telemetry.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    admin = _seed(init_db(str(db_path)))
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", admin.raw_token)
        overview = client.get("/api/v1/telemetry/overview?range=Last%2030%20days")
        usage = client.get("/api/v1/telemetry/usage?page=2")
        incidents = client.get("/api/v1/telemetry/incidents")
        events = client.get("/api/v1/telemetry/events?page=2")

    assert overview.status_code == usage.status_code == incidents.status_code == events.status_code == 200
    overview_data = overview.json()["data"]
    assert overview_data["range_label"] == "Last 30 days"
    assert overview_data["retention_days"] == 90
    assert overview_data["health"] == {
        "label": "Critical",
        "tone": "critical",
        "note": "Immediate attention needed",
    }
    assert overview_data["extraction"]["total"] == 30
    assert overview_data["usage"]["calls"] == 30
    assert overview_data["usage"]["input_tokens"] == 3000

    usage_data = usage.json()["data"]
    assert usage_data["page"] == {
        "page": 2,
        "page_size": 25,
        "total_items": 30,
        "total_pages": 2,
        "has_previous": True,
        "has_next": False,
    }
    assert usage_data["rows"][0]["correlation_id"] == "usage-25"
    assert len(usage_data["rows"]) == 5

    incident_data = incidents.json()["data"]
    assert len(incident_data["items"]) == 3
    assert incident_data["items"][0]["detail"] in {"redacted failure", "timeout"}

    event_data = events.json()["data"]
    assert event_data["page"]["total_items"] == 30
    assert event_data["rows"][0]["correlation_id"] == "event-25"
    assert len(event_data["rows"]) == 5
    serialized = " ".join((overview.text, usage.text, incidents.text, events.text))
    assert "must-not-cross-api" not in serialized
    assert "/private/file.pdf" not in serialized
    assert "metadata_json" not in serialized


def test_telemetry_api_validates_range_and_pagination_with_stable_errors(monkeypatch, tmp_path):
    db_path = tmp_path / "api-telemetry-validation.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    admin = _seed(init_db(str(db_path)), count=0)
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", admin.raw_token)
        invalid_range = client.get("/api/v1/telemetry/overview?range=Yesterday")
        invalid_page = client.get("/api/v1/telemetry/events?page=0")
        empty = client.get("/api/v1/telemetry/usage")

    assert invalid_range.status_code == 400
    assert invalid_range.json()["error_code"] == "validation.failed"
    assert invalid_range.json()["field_errors"] == [
        {"field": "range", "message": "Unsupported telemetry range.", "code": "invalid"}
    ]
    assert invalid_page.status_code == 422
    assert invalid_page.json()["error_code"] == "http.validation_failed"
    assert empty.status_code == 200
    assert empty.json()["data"]["aggregate"]["calls"] == 0
    assert empty.json()["data"]["rows"] == []


def test_openapi_describes_telemetry_regions(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "api-telemetry-openapi.db"))
    schema = create_app(_settings()).openapi()
    for path in ENDPOINTS:
        assert schema["paths"][path]["get"]["responses"]["200"]
