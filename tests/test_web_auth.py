from __future__ import annotations

from fastapi.testclient import TestClient

from core.database import AuditEvent, WebSession, init_db
from core.platform.unit_of_work import UnitOfWork
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter
from web.settings import WebSettings


def _settings(*, password: str = "development-secret") -> WebSettings:
    return WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
        local_password=password,
        local_admin_email="local-admin@example.test",
    )


def test_anonymous_root_renders_access_gate(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "auth-root.db"))

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        response = client.get("/")

    assert response.status_code == 200
    assert '<main class="auth-main"' in response.text
    assert "Sign in to the operations desk" in response.text
    assert "Development password" in response.text
    assert "Gmail" in response.text
    assert "Dashboard" not in response.text
    assert response.cookies.get("coi_login_csrf")


def test_safe_return_target_rejects_external_redirect(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "auth-next.db"))

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        response = client.get("/?next=https://attacker.example/collect")

    assert 'name="next" value="/dashboard"' in response.text


def test_local_login_uses_generic_failure_and_issues_session(monkeypatch, tmp_path):
    db_path = tmp_path / "auth-local.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    settings = _settings()

    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        gate = client.get("/")
        csrf = gate.cookies.get("coi_login_csrf")
        failed = client.post(
            "/auth/local-login",
            data={"_csrf": csrf, "password": "wrong", "next": "/dashboard"},
            follow_redirects=False,
        )
        success = client.post(
            "/auth/local-login",
            data={"_csrf": csrf, "password": settings.local_password, "next": "/dashboard"},
            follow_redirects=False,
        )

    assert failed.status_code == 303
    assert failed.headers["location"] == "/?error=invalid_login"
    assert success.status_code == 303
    assert success.headers["location"] == "/dashboard"
    cookie = success.headers["set-cookie"]
    assert "coi_session=" in cookie
    assert "HttpOnly" in cookie
    assert "SameSite=lax" in cookie

    engine = init_db(str(db_path))
    with UnitOfWork(engine) as uow:
        session_row = uow.session.query(WebSession).one()
        assert session_row.revoked_at is None
        assert uow.session.query(AuditEvent).filter_by(action="auth.login").count() == 1


def test_logout_requires_csrf_then_revokes_session(monkeypatch, tmp_path):
    db_path = tmp_path / "auth-logout.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    settings = _settings()

    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        gate = client.get("/")
        login_csrf = gate.cookies.get("coi_login_csrf")
        client.post(
            "/auth/local-login",
            data={"_csrf": login_csrf, "password": settings.local_password},
            follow_redirects=False,
        )
        engine = init_db(str(db_path))
        with UnitOfWork(engine) as uow:
            csrf = str(uow.session.query(WebSession).one().csrf_token)

        rejected = client.post("/auth/logout", follow_redirects=False)
        logged_out = client.post(
            "/auth/logout",
            data={"_csrf": csrf},
            follow_redirects=False,
        )

    assert rejected.status_code == 403
    assert rejected.json()["error_code"] == "csrf.invalid"
    assert logged_out.status_code == 303
    assert logged_out.headers["location"] == "/"
    assert "Max-Age=0" in logged_out.headers["set-cookie"]

    with UnitOfWork(engine) as uow:
        assert uow.session.query(WebSession).one().revoked_at is not None
        assert uow.session.query(AuditEvent).filter_by(action="auth.logout").count() == 1


def test_google_login_reports_unconfigured_provider(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "auth-google.db"))

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        response = client.get("/auth/login", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/?error=google_unavailable"
