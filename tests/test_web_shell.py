from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from core.application.web_sessions import WebSessionService
from core.database import AppUser, init_db
from core.platform.unit_of_work import UnitOfWork
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter
from web.settings import WebSettings

OPERATOR_LABELS = ("Dashboard", "Process Policies", "Database", "Create COI")
ADMIN_LABELS = ("Bitrix Premiums", "Telemetry", "Evaluation Corpus", "Audit Log")
REPO_ROOT = Path(__file__).resolve().parents[1]


def _settings() -> WebSettings:
    return WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
    )


def _session(engine, *, role: str, email: str):
    with UnitOfWork(engine) as uow:
        user = AppUser(email=email, role=role, status="approved")
        uow.session.add(user)
        uow.session.flush()
        created = WebSessionService(uow.session).create(int(user.id))
        uow.commit()
        return created


def test_anonymous_dashboard_is_not_rendered(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "shell-anonymous.db"))

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        response = client.get("/dashboard")

    assert response.status_code == 401
    assert response.json()["error_code"] == "auth.unauthorized"
    assert "Authenticated workspace" not in response.text


def test_operator_shell_has_only_operator_destinations(monkeypatch, tmp_path):
    db_path = tmp_path / "shell-operator.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _session(init_db(str(db_path)), role="user", email="operator@example.com")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.get("/dashboard")

    assert response.status_code == 200
    for label in OPERATOR_LABELS:
        assert f">{label}<" in response.text
    for label in ADMIN_LABELS + ("Settings",):
        assert f">{label}<" not in response.text
    assert 'href="/dashboard" aria-current="page"' in response.text
    assert "operator@example.com" in response.text
    assert "Operator" in response.text


def test_admin_shell_has_all_destinations_and_settings(monkeypatch, tmp_path):
    db_path = tmp_path / "shell-admin.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _session(init_db(str(db_path)), role="admin", email="admin@example.com")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.get("/dashboard")

    assert response.status_code == 200
    for label in OPERATOR_LABELS + ADMIN_LABELS + ("Settings",):
        assert f">{label}<" in response.text
    assert "admin@example.com" in response.text
    assert "Admin" in response.text


def test_operator_direct_admin_route_is_forbidden(monkeypatch, tmp_path):
    db_path = tmp_path / "shell-forbidden.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _session(init_db(str(db_path)), role="user", email="operator@example.com")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.get("/admin/telemetry")

    assert response.status_code == 403
    assert response.json()["error_code"] == "auth.missing_capability"


def test_shell_contains_accessible_navigation_and_logout(monkeypatch, tmp_path):
    db_path = tmp_path / "shell-accessibility.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _session(init_db(str(db_path)), role="admin", email="admin@example.com")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.get("/database")

    assert response.status_code == 200
    assert 'class="skip-link" href="#main-content"' in response.text
    assert '<nav aria-label="Primary"' in response.text
    assert '<main class="content" id="main-content"' in response.text
    assert 'aria-controls="shell-nav" aria-expanded="false"' in response.text
    assert 'class="rail-collapse-toggle"' in response.text
    assert 'class="rail-brand-toggle"' in response.text
    assert 'class="rail-popover" role="tooltip"' in response.text
    assert 'aria-label="Open Sidebar"' in response.text
    # Pre-paint nav state lives in nav-prepaint.js (external, CSP has no inline
    # script); the asset itself carries the persisted-state key.
    assert "/js/nav-prepaint.js" in response.text
    nav_prepaint = Path("web/static/js/nav-prepaint.js").read_text(encoding="utf-8")
    assert "tni.nav.collapsed" in nav_prepaint
    assert 'class="nav-icon"' in response.text
    assert 'title="{{ item.label }}"' not in response.text
    assert 'aria-controls="shell-nav" aria-expanded="true"' in response.text
    assert 'aria-label="Collapse navigation"' in response.text
    assert response.text.count('class="nav-icon"') >= 7
    assert 'class="nav-link-label">Dashboard</span>' in response.text
    assert 'class="nav-link-label">Audit Log</span>' in response.text
    assert 'aria-label="Close navigation"' in response.text
    assert 'action="/auth/logout"' in response.text
    assert 'name="_csrf"' in response.text
    assert 'href="/database" aria-current="page"' in response.text
    assert "Gmail" in response.text and "Not configured" in response.text
    assert "Usage" in response.text
    assert 'role="search"' not in response.text
    assert "Search policies, insureds, VINs" not in response.text


def test_streamlit_visual_tokens_have_one_stable_source_of_truth():
    tokens = (REPO_ROOT / "web" / "static" / "css" / "tokens.css").read_text(encoding="utf-8")
    shell = (REPO_ROOT / "web" / "static" / "css" / "shell.css").read_text(encoding="utf-8")

    assert "--brand: #005aa9;" in tokens
    assert "--canvas: #f8f9fa;" in tokens
    assert "--surface: #ffffff;" in tokens
    assert "--radius-md: 8px;" in tokens
    assert "@supports (color: oklch" not in tokens
    assert "--brand:" not in shell
    assert "--canvas:" not in shell


def test_create_coi_destination_is_migrated_shell(monkeypatch, tmp_path):
    db_path = tmp_path / "shell-placeholder.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _session(init_db(str(db_path)), role="user", email="operator@example.com")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.get("/coi/create")

    assert response.status_code == 200
    assert "Not yet migrated" not in response.text
    assert "Create COI" in response.text
    assert 'id="create-coi-query"' in response.text
    assert "COI History" not in response.text


def test_settings_destination_is_migrated_and_guarded(monkeypatch, tmp_path):
    db_path = tmp_path / "shell-settings.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _session(init_db(str(db_path)), role="admin", email="admin@example.com")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.get("/admin/settings")

    assert response.status_code == 200
    assert "Not yet migrated" not in response.text
    assert "Manage access, operational controls" in response.text
    assert 'href="/admin/settings" aria-label="Settings"' in response.text
    assert 'aria-current="page"' in response.text


def test_shell_assets_use_settings_asset_version(monkeypatch, tmp_path):
    db_path = tmp_path / "shell-asset-version.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _session(init_db(str(db_path)), role="user", email="operator@example.com")
    settings = WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
        asset_version="build-xyz",
    )
    source = (REPO_ROOT / "web" / "routes" / "shell.py").read_text(encoding="utf-8")

    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.get("/database")

    assert response.status_code == 200
    assert "?v=build-xyz" in response.text
    assert "git rev-parse" not in source
    assert "subprocess" not in source


def test_shell_status_cache_removes_repeated_navigation_queries(monkeypatch, tmp_path):
    db_path = tmp_path / "shell-cache.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _session(init_db(str(db_path)), role="admin", email="admin@example.com")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        first = client.get("/admin/settings")
        second = client.get("/admin/settings")

    # The first navigation also counts unread notifications for the bell; a
    # repeat navigation within the cache window adds nothing.
    assert 'desc="7 queries"' in first.headers["Server-Timing"]
    assert 'desc="5 queries"' in second.headers["Server-Timing"]


def test_signed_in_pages_are_marked_no_store(monkeypatch, tmp_path):
    db_path = tmp_path / "shell-no-store.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _session(init_db(str(db_path)), role="user", email="operator@example.com")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.get("/dashboard")

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "private, no-store"


def test_operator_shell_hides_organisation_usage_and_cost(monkeypatch, tmp_path):
    db_path = tmp_path / "shell-usage-operator.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _session(init_db(str(db_path)), role="user", email="operator@example.com")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.get("/dashboard")
        assert client.app.state.shell_status_cache.get_usage() is None

    assert response.status_code == 200
    assert "<dt>Usage</dt>" not in response.text
    assert "topbar-meta" not in response.text
    assert " calls</dd>" not in response.text


def test_admin_shell_shows_usage(monkeypatch, tmp_path):
    db_path = tmp_path / "shell-usage-admin.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _session(init_db(str(db_path)), role="admin", email="admin@example.com")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.get("/dashboard")

    assert response.status_code == 200
    assert "<dt>Usage</dt>" in response.text
    assert "topbar-meta" in response.text
