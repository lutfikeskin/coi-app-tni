from __future__ import annotations

from fastapi.testclient import TestClient

from core.application.web_sessions import WebSessionService
from core.database import AppUser, init_db
from core.platform.unit_of_work import UnitOfWork
from web.app import create_app
from web.settings import WebSettings


def _authenticated_client(
    monkeypatch,
    tmp_path,
    *,
    role: str = "operator",
    workflows: tuple[str, ...] = ("foundation", "dashboard"),
):
    db_path = tmp_path / "api-v1.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    with UnitOfWork(engine) as uow:
        user = AppUser(email="operator@example.com", role=role, status="approved")
        uow.session.add(user)
        uow.session.flush()
        user_id = int(user.id)
        created = WebSessionService(uow.session).create(user_id)
        uow.commit()

    settings = WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
        react_enabled_workflows=workflows,
    )
    return create_app(settings), created, user_id


def test_session_bootstrap_requires_authentication(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "api-v1-unauthorized.db"))

    with TestClient(create_app()) as client:
        response = client.get("/api/v1/session")

    assert response.status_code == 401
    assert response.json()["error_code"] == "auth.unauthorized"


def test_session_bootstrap_returns_safe_typed_actor_data(monkeypatch, tmp_path):
    app, created, user_id = _authenticated_client(monkeypatch, tmp_path)

    with TestClient(app) as client:
        client.cookies.set("coi_session", created.raw_token)
        response = client.get("/api/v1/session")

    assert response.status_code == 200
    assert response.json() == {
        "data": {
            "user_id": user_id,
            "email": "operator@example.com",
            "display_name": None,
            "role": "operator",
            "capabilities": [
                "coi.compose",
                "database.export",
                "gmail.connect",
                "policy.delete",
                "policy.read",
                "policy.write",
            ],
            "csrf_token": created.csrf_token,
            "enabled_workflows": ["dashboard", "foundation"],
        }
    }
    serialized = response.text
    assert created.raw_token not in serialized
    assert "google_client_secret" not in serialized
    assert "gmail_token_encryption_key" not in serialized


def test_shell_bootstrap_returns_operator_navigation_and_safe_status(monkeypatch, tmp_path):
    app, created, _ = _authenticated_client(monkeypatch, tmp_path)

    with TestClient(app) as client:
        client.cookies.set("coi_session", created.raw_token)
        response = client.get("/api/v1/shell")

    assert response.status_code == 200
    data = response.json()["data"]
    assert [item["key"] for item in data["navigation"]] == [
        "dashboard",
        "process-policies",
        "database",
        "create-coi",
    ]
    assert all(item["group"] == "primary" for item in data["navigation"])
    assert data["navigation"][0]["href"] == "/app/dashboard"
    assert data["settings_href"] is None
    assert data["gmail"] == {
        "configured": False,
        "state": "unconfigured",
        "label": "Gmail not configured",
        "authorized_email": None,
        "connect_allowed": False,
        "disconnect_allowed": False,
    }
    assert data["gemini"] == {
        "state": "unconfigured",
        "label": "Not configured",
    }
    assert data["usage"] == {
        "state": "available",
        "label": "Usage available",
        "daily_cost": 0.0,
        "daily_calls": 0,
    }


def test_shell_bootstrap_returns_admin_navigation_and_settings(monkeypatch, tmp_path):
    app, created, _ = _authenticated_client(monkeypatch, tmp_path, role="admin")

    with TestClient(app) as client:
        client.cookies.set("coi_session", created.raw_token)
        response = client.get("/api/v1/shell")

    assert response.status_code == 200
    data = response.json()["data"]
    assert [item["key"] for item in data["navigation"]] == [
        "dashboard",
        "process-policies",
        "database",
        "create-coi",
        "bitrix-premiums",
        "telemetry",
        "audit-log",
    ]
    assert [item["group"] for item in data["navigation"][-3:]] == [
        "admin",
        "admin",
        "admin",
    ]
    assert data["settings_href"] == "/admin/settings"


def test_shell_bootstrap_keeps_jinja_dashboard_when_react_workflow_is_disabled(
    monkeypatch, tmp_path
):
    app, created, _ = _authenticated_client(
        monkeypatch,
        tmp_path,
        workflows=("foundation",),
    )
    with TestClient(app) as client:
        client.cookies.set("coi_session", created.raw_token)
        response = client.get("/api/v1/shell")

    dashboard = next(item for item in response.json()["data"]["navigation"] if item["key"] == "dashboard")
    assert dashboard["href"] == "/dashboard"


def test_shell_bootstrap_maps_database_only_when_react_workflow_is_enabled(
    monkeypatch, tmp_path
):
    app, created, _ = _authenticated_client(
        monkeypatch,
        tmp_path,
        workflows=("foundation", "database"),
    )
    with TestClient(app) as client:
        client.cookies.set("coi_session", created.raw_token)
        response = client.get("/api/v1/shell")

    database = next(item for item in response.json()["data"]["navigation"] if item["key"] == "database")
    dashboard = next(item for item in response.json()["data"]["navigation"] if item["key"] == "dashboard")
    assert database["href"] == "/app/database/policies"
    assert dashboard["href"] == "/dashboard"


def test_shell_bootstrap_maps_telemetry_only_when_react_workflow_is_enabled(
    monkeypatch, tmp_path
):
    enabled_app, enabled_session, _ = _authenticated_client(
        monkeypatch,
        tmp_path,
        role="admin",
        workflows=("foundation", "telemetry"),
    )
    with TestClient(enabled_app) as client:
        client.cookies.set("coi_session", enabled_session.raw_token)
        enabled = client.get("/api/v1/shell")

    telemetry = next(
        item for item in enabled.json()["data"]["navigation"] if item["key"] == "telemetry"
    )
    assert telemetry["href"] == "/app/telemetry"

    disabled_app = create_app(
        WebSettings(
            environment="development",
            public_origin="http://testserver",
            allowed_hosts=("testserver",),
            react_enabled_workflows=("foundation",),
        )
    )
    with TestClient(disabled_app) as client:
        client.cookies.set("coi_session", enabled_session.raw_token)
        disabled = client.get("/api/v1/shell")

    telemetry = next(
        item for item in disabled.json()["data"]["navigation"] if item["key"] == "telemetry"
    )
    assert telemetry["href"] == "/admin/telemetry"


def test_shell_bootstrap_maps_audit_only_when_react_workflow_is_enabled(
    monkeypatch, tmp_path
):
    enabled_app, enabled_session, _ = _authenticated_client(
        monkeypatch,
        tmp_path,
        role="admin",
        workflows=("foundation", "audit-log"),
    )
    with TestClient(enabled_app) as client:
        client.cookies.set("coi_session", enabled_session.raw_token)
        enabled = client.get("/api/v1/shell")

    audit = next(item for item in enabled.json()["data"]["navigation"] if item["key"] == "audit-log")
    assert audit["href"] == "/app/audit-log"


def test_shell_bootstrap_maps_process_policies_only_when_react_workflow_is_enabled(
    monkeypatch, tmp_path
):
    enabled_app, enabled_session, _ = _authenticated_client(
        monkeypatch,
        tmp_path,
        role="admin",
        workflows=("foundation", "process-policies"),
    )
    with TestClient(enabled_app) as client:
        client.cookies.set("coi_session", enabled_session.raw_token)
        enabled = client.get("/api/v1/shell")

    item = next(
        entry
        for entry in enabled.json()["data"]["navigation"]
        if entry["key"] == "process-policies"
    )
    assert item["href"] == "/app/policies/process"

    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "api-v1-pp-disabled.db"))
    engine = init_db(str(tmp_path / "api-v1-pp-disabled.db"))
    with UnitOfWork(engine) as uow:
        user = AppUser(email="pp-disabled@example.com", role="admin", status="approved")
        uow.session.add(user)
        uow.session.flush()
        disabled_session = WebSessionService(uow.session).create(int(user.id))
        uow.commit()
    disabled_app = create_app(
        WebSettings(
            environment="development",
            public_origin="http://testserver",
            allowed_hosts=("testserver",),
            react_enabled_workflows=("foundation",),
        )
    )
    with TestClient(disabled_app) as client:
        client.cookies.set("coi_session", disabled_session.raw_token)
        disabled = client.get("/api/v1/shell")

    fallback = next(
        entry
        for entry in disabled.json()["data"]["navigation"]
        if entry["key"] == "process-policies"
    )
    assert fallback["href"] == "/policies/process"


def test_openapi_describes_v1_session_but_is_not_public(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "api-v1-openapi.db"))
    app = create_app()
    schema = app.openapi()

    operation = schema["paths"]["/api/v1/session"]["get"]
    assert operation["responses"]["200"]["content"]["application/json"]["schema"]
    assert schema["paths"]["/api/v1/shell"]["get"]["responses"]["200"]

    with TestClient(app) as client:
        public_schema = client.get("/openapi.json")

    assert public_schema.status_code == 404
    assert public_schema.json()["error_code"] == "http.404"


def test_react_routes_serve_only_the_spa_namespace(monkeypatch, tmp_path):
    dist_dir = tmp_path / "react-dist"
    assets_dir = dist_dir / "assets"
    assets_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text(
        "<!doctype html><main id='root'>React foundation</main>",
        encoding="utf-8",
    )
    (assets_dir / "app.js").write_text("export {};", encoding="utf-8")
    app, created, _ = _authenticated_client(monkeypatch, tmp_path)
    app.state.web_settings = WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
        react_dist_dir=str(dist_dir),
    )
    # create_app installs routes from its settings, so rebuild with the test directory.
    app = create_app(app.state.web_settings)

    with TestClient(app) as client:
        unauthenticated = client.get("/app/dashboard", follow_redirects=False)
        client.cookies.set("coi_session", created.raw_token)
        root = client.get("/app")
        nested = client.get("/app/dashboard")
        asset = client.get("/app/assets/app.js")
        missing_api = client.get("/api/v1/not-found")

    assert unauthenticated.status_code == 303
    assert unauthenticated.headers["location"] == "/?next=%2Fapp%2Fdashboard"
    assert root.status_code == 200
    assert nested.status_code == 200
    assert "React foundation" in nested.text
    assert root.headers["cache-control"] == "no-cache"
    assert asset.status_code == 200
    assert asset.text == "export {};"
    assert missing_api.status_code == 404
    assert missing_api.headers["content-type"].startswith("application/json")


def test_missing_react_build_fails_safely_without_catching_assets(monkeypatch, tmp_path):
    _, created, _ = _authenticated_client(monkeypatch, tmp_path)
    app = create_app(
        WebSettings(
            environment="development",
            public_origin="http://testserver",
            allowed_hosts=("testserver",),
            react_dist_dir=str(tmp_path / "missing-react-dist"),
        )
    )

    with TestClient(app) as client:
        client.cookies.set("coi_session", created.raw_token)
        page = client.get("/app")
        asset = client.get("/app/assets/missing.js")

    assert page.status_code == 503
    assert page.json()["error_code"] == "http.503"
    assert asset.status_code == 404
    assert asset.headers["content-type"].startswith("application/json")
