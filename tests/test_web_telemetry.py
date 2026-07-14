from __future__ import annotations

from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from core.application.web_sessions import WebSessionService
from core.database import ApiUsage, AppEvent, AppUser, init_db
from core.platform.unit_of_work import UnitOfWork
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter
from web.settings import WebSettings


def _settings() -> WebSettings:
    return WebSettings(environment="development", public_origin="http://testserver", allowed_hosts=("testserver",))


def _seed(engine, *, role: str = "admin", count: int = 30):
    with UnitOfWork(engine) as uow:
        user = AppUser(email=f"telemetry-{role}@example.com", role=role, status="approved")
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


def test_telemetry_is_admin_only(monkeypatch, tmp_path):
    db_path = tmp_path / "telemetry-guard.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    operator = _seed(init_db(str(db_path)), role="user", count=1)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        anonymous = client.get("/admin/telemetry")
        client.cookies.set("coi_session", operator.raw_token)
        forbidden = client.get("/admin/telemetry")

    assert anonymous.status_code == 401
    assert forbidden.status_code == 403
    assert forbidden.json()["error_code"] == "auth.missing_capability"


def test_telemetry_renders_health_metrics_incidents_and_raw_pages(monkeypatch, tmp_path):
    db_path = tmp_path / "telemetry-page.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    admin = _seed(init_db(str(db_path)))

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", admin.raw_token)
        response = client.get("/admin/telemetry")
        second_events = client.get("/admin/telemetry?event_page=2")

    assert response.status_code == second_events.status_code == 200
    assert "Not yet migrated" not in response.text
    assert "Telemetry" in response.text
    assert "Critical" in response.text
    assert "Extractions" in response.text
    assert "Failure rate" in response.text
    assert "LLM usage" in response.text
    assert "Recent incidents" in response.text
    assert "Event summary" in response.text
    assert "Raw recent app events" in response.text
    assert "Page 1 of 2 · 30 rows" in response.text
    assert "Page 2 of 2 · 30 rows" in second_events.text
    assert "event-29" in second_events.text


def test_telemetry_range_is_url_backed_and_htmx_returns_fragment(monkeypatch, tmp_path):
    db_path = tmp_path / "telemetry-range.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    admin = _seed(init_db(str(db_path)), count=3)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", admin.raw_token)
        full = client.get("/admin/telemetry?range=Last%207%20days")
        fragment = client.get(
            "/admin/telemetry?range=Last%207%20days",
            headers={"HX-Request": "true"},
        )
        invalid = client.get("/admin/telemetry?range=Yesterday")

    assert full.status_code == fragment.status_code == 200
    assert 'option value="Last 7 days" selected' in full.text
    assert '<div id="telemetry-content">' in fragment.text
    assert "<html" not in fragment.text
    assert invalid.status_code == 400
    assert invalid.json()["error_code"] == "validation.failed"


def test_telemetry_empty_state_is_explicit(monkeypatch, tmp_path):
    db_path = tmp_path / "telemetry-empty.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    admin = _seed(init_db(str(db_path)), count=0)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", admin.raw_token)
        response = client.get("/admin/telemetry")

    assert response.status_code == 200
    assert "Healthy" in response.text
    assert "No incidents in the selected range." in response.text
    assert "No LLM usage rows for this range." in response.text
    assert "No telemetry events for this range." in response.text
