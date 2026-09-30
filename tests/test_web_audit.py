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


def _settings() -> WebSettings:
    return WebSettings(
        environment="development", public_origin="http://testserver", allowed_hosts=("testserver",)
    )


def _seed(engine, *, role: str, count: int = 3):
    with UnitOfWork(engine) as uow:
        user = AppUser(email=f"{role}@example.com", role=role, status="approved")
        policy = Policy(policy_number="AUDIT-POLICY", insured_name="Audit Freight LLC")
        uow.session.add_all([user, policy])
        uow.session.flush()
        session = WebSessionService(uow.session).create(int(user.id))
        service = AuditService(uow.session)
        for index in range(count):
            service.record(
                "policy.saved" if index % 2 == 0 else "coi.generated",
                category="policy" if index % 2 == 0 else "coi",
                outcome="success" if index % 3 else "failure",
                actor=AuditActor(user_id=int(user.id), email=user.email, role=role),
                object_type="policy",
                object_id=int(policy.id),
                metadata={
                    "source": "web",
                    "operation_id": f"op-{index}",
                    "token": "must-not-render",
                },
                timestamp=datetime(2026, 7, 14, 12, 0) - timedelta(minutes=index),
                commit=False,
            )
        uow.commit()
        return session, int(policy.id)


def test_audit_log_is_admin_only(monkeypatch, tmp_path):
    db_path = tmp_path / "web-audit-guard.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    operator, _ = _seed(engine, role="user")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        anonymous = client.get("/admin/audit-log")
        client.cookies.set("coi_session", operator.raw_token)
        forbidden = client.get("/admin/audit-log")

    assert anonymous.status_code == 401
    assert forbidden.status_code == 403
    assert forbidden.json()["error_code"] == "auth.missing_capability"


def test_audit_log_renders_filters_sanitized_rows_and_htmx_fragment(monkeypatch, tmp_path):
    db_path = tmp_path / "web-audit-page.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    admin, policy_id = _seed(engine, role="admin")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", admin.raw_token)
        full = client.get("/admin/audit-log?action=policy.saved&outcome=success")
        fragment = client.get(
            "/admin/audit-log?action=policy.saved&outcome=success",
            headers={"HX-Request": "true"},
        )

    assert full.status_code == fragment.status_code == 200
    assert "Not yet migrated" not in full.text
    assert "Audit Log" in full.text
    assert 'option value="policy.saved" selected' in full.text
    assert 'option value="success" selected' in full.text
    # The expandable row shows what the event stores, sanitized.
    assert "<dt>Operation id</dt><dd>op-2</dd>" in full.text
    assert "<dt>Source</dt><dd>web</dd>" in full.text
    assert "<dt>Actor role</dt><dd>admin</dd>" in full.text
    assert "<dt>Event ID</dt>" in full.text
    assert "must-not-render" not in full.text
    assert f'<a href="/database/policies/{policy_id}">Policy #{policy_id}</a>' in full.text
    assert f'href="/database/policies/{policy_id}/history">Open policy history</a>' in full.text
    assert "Action: policy.saved · Outcome: success" in full.text
    assert '<section id="audit-results"' in fragment.text
    assert "<html" not in fragment.text
    # The export is a file download: boosted navigation would fetch it with
    # HTMX and reject the CSV body, so the link opts out.
    export_link = full.text.split('id="audit-export"')[1].split(">")[0]
    assert 'hx-boost="false"' in export_link and " download" in export_link
    # The export link follows the filters, so the fragment refreshes it.
    assert 'id="audit-export"' in fragment.text
    assert 'hx-swap-oob="outerHTML"' in fragment.text
    assert "action=policy.saved&amp;outcome=success" in fragment.text


def test_audit_pagination_preserves_filters(monkeypatch, tmp_path):
    db_path = tmp_path / "web-audit-pages.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    admin, _ = _seed(init_db(str(db_path)), role="admin", count=205)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", admin.raw_token)
        first = client.get("/admin/audit-log?category=policy")
        second = client.get("/admin/audit-log?category=policy&page=2")

    assert first.status_code == second.status_code == 200
    assert "Page 1 of 2" in first.text
    assert "Showing <strong>1–100</strong> of <strong>103</strong> events" in first.text
    assert "category=policy&amp;page=2" in first.text
    assert "Showing <strong>101–103</strong>" in second.text
    assert "Page 2 of 2" in second.text


def test_audit_invalid_filters_are_rejected(monkeypatch, tmp_path):
    db_path = tmp_path / "web-audit-invalid.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    admin, _ = _seed(init_db(str(db_path)), role="admin")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", admin.raw_token)
        unknown = client.get("/admin/audit-log?action=unknown.action")
        reversed_dates = client.get("/admin/audit-log?start_date=2026-07-15&end_date=2026-07-14")

    assert unknown.status_code == 400
    assert unknown.json()["error_code"] == "validation.failed"
    assert reversed_dates.status_code == 400


def test_audit_export_is_sanitized_and_recorded_once(monkeypatch, tmp_path):
    db_path = tmp_path / "web-audit-export.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    admin, _ = _seed(engine, role="admin")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", admin.raw_token)
        response = client.get("/admin/audit-log/export?action=policy.saved")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert response.headers["cache-control"] == "private, no-store"
    assert "attachment; filename=" in response.headers["content-disposition"]
    assert b"policy.saved" in response.content
    assert b"must-not-render" not in response.content
    with UnitOfWork(engine) as uow:
        assert uow.session.query(AuditEvent).filter_by(action="audit.exported").count() == 1
