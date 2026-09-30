from __future__ import annotations

from fastapi.testclient import TestClient

from core.application.web_sessions import WebSessionService
from core.database import ApiUsage, AppUser, init_db
from core.platform.unit_of_work import UnitOfWork
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter
from web.settings import WebSettings


def _settings(*, gemini_api_key: str = "") -> WebSettings:
    return WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
        gemini_api_key=gemini_api_key,
    )


def _session(engine, *, role: str = "admin", email: str = "admin@example.com"):
    with UnitOfWork(engine) as uow:
        user = AppUser(email=email, role=role, status="approved")
        uow.session.add(user)
        uow.session.flush()
        session = WebSessionService(uow.session).create(int(user.id))
        uow.commit()
        return session


def _post(client, session, path: str, data: dict | None = None):
    payload = {"_csrf": session.csrf_token, **(data or {})}
    return client.post(
        path,
        data=payload,
        headers={"X-CSRF-Token": session.csrf_token, "HX-Request": "true"},
    )


def test_settings_page_is_admin_only_and_organized(monkeypatch, tmp_path):
    db_path = tmp_path / "settings-page.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    admin = _session(engine)
    operator = _session(engine, role="user", email="operator@example.com")

    with TestClient(
        create_app(_settings(gemini_api_key="private-key"), rate_limiter=MemoryRateLimiter())
    ) as client:
        client.cookies.set("coi_session", operator.raw_token)
        assert client.get("/admin/settings").status_code == 403
        client.cookies.set("coi_session", admin.raw_token)
        pages = {
            section: client.get("/admin/settings", params={"section": section})
            for section in ("users", "extraction", "usage", "retention")
        }
        unknown = client.get("/admin/settings", params={"section": "backup"})

    for section, response in pages.items():
        assert response.status_code == 200
        # One section at a time; the side menu links every section.
        for label in ("Users", "Extraction", "Usage", "Retention"):
            assert f">{label}<" in response.text or f">{label}</a>" in response.text
        assert f'href="/admin/settings?section={section}" aria-current="page"' in response.text
        assert ">Backup<" not in response.text
        assert "/admin/settings/backup" not in response.text
        assert "private-key" not in response.text
        assert 'type="password"' not in response.text
        assert "Import" not in response.text
    assert ">Configured</span>" in pages["extraction"].text
    assert 'id="users-heading"' in pages["users"].text
    assert 'id="retention"' not in pages["users"].text
    # An unknown section shows Users rather than failing.
    assert unknown.status_code == 200
    assert 'href="/admin/settings?section=users" aria-current="page"' in unknown.text


def test_extraction_settings_name_the_configured_provider_and_its_key(monkeypatch, tmp_path):
    db_path = tmp_path / "settings-provider.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setattr("core.extraction_contract.EXTRACTION_PROVIDER", "openai")
    monkeypatch.setattr("web.routes.settings.EXTRACTION_PROVIDER", "openai")
    monkeypatch.setattr("web.routes.shell.EXTRACTION_PROVIDER", "openai")
    engine = init_db(str(db_path))
    admin = _session(engine)

    # Only a Gemini key: the OpenAI provider is not configured.
    with TestClient(
        create_app(_settings(gemini_api_key="private-key"), rate_limiter=MemoryRateLimiter())
    ) as client:
        client.cookies.set("coi_session", admin.raw_token)
        page = client.get("/admin/settings", params={"section": "extraction"})

    assert page.status_code == 200
    assert "<dt>Provider</dt><dd>OpenAI</dd>" in page.text
    assert ">Not configured</span>" in page.text
    assert "Set OPENAI_API_KEY in the deployment environment" in page.text
    # The service status panel names the same provider.
    assert "<dt>OpenAI</dt>" in page.text
    assert "private-key" not in page.text


def test_settings_user_approval_refreshes_users_fragment(monkeypatch, tmp_path):
    db_path = tmp_path / "settings-users.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _session(engine)
    with UnitOfWork(engine) as uow:
        pending = AppUser(email="pending@example.com", role="user", status="pending")
        uow.session.add(pending)
        uow.session.flush()
        pending_id = int(pending.id)
        uow.commit()

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = _post(client, session, f"/admin/settings/users/{pending_id}/approve")

    assert response.status_code == 200
    assert "Approved pending@example.com." in response.text
    assert "0 pending" in response.text
    # The side menu's pending count is refreshed out of band.
    assert (
        '<nav id="settings-nav" class="settings-nav" aria-label="Settings sections" hx-swap-oob="outerHTML">'
        in (response.text)
    )
    assert "settings-nav-count" not in response.text


def test_settings_deny_asks_first_and_names_the_user(monkeypatch, tmp_path):
    db_path = tmp_path / "settings-deny.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _session(engine)
    with UnitOfWork(engine) as uow:
        uow.session.add(AppUser(email="waiting@example.com", role="user", status="pending"))
        uow.commit()

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get("/admin/settings")

    assert 'data-confirm="Deny waiting@example.com? They will not be able to sign in' in page.text
    assert "a denied user can't be approved again" in page.text
    assert (
        '<span class="settings-nav-count">1<span class="visually-hidden"> pending</span>'
        in page.text
    )


def test_settings_retention_shows_what_a_cleanup_would_delete(monkeypatch, tmp_path):
    from datetime import datetime, timedelta

    from core.database import AppEvent, AuditEvent

    db_path = tmp_path / "settings-retention-preview.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _session(engine)
    old = datetime.utcnow() - timedelta(days=4000)
    with UnitOfWork(engine) as uow:
        uow.session.add_all(
            [
                AppEvent(event_name="old", category="test", status="success", timestamp=old),
                AppEvent(event_name="old", category="test", status="success", timestamp=old),
                AppEvent(event_name="new", category="test", status="success"),
                AuditEvent(
                    event_uuid="00000000-0000-4000-8000-000000000001",
                    action="old.audit",
                    category="test",
                    outcome="success",
                    timestamp=old,
                ),
            ]
        )
        uow.commit()

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        before = client.get("/admin/settings", params={"section": "retention"})
        purged = _post(
            client, session, "/admin/settings/retention/telemetry", {"confirm": "telemetry"}
        )

    assert "2 older records would be deleted" in before.text
    assert "1 older record would be deleted" in before.text
    # The count and the purge select the same rows.
    assert "Deleted 2 old telemetry events." in purged.text
    assert "0 older records would be deleted" in purged.text


def test_settings_usage_reset_requires_confirmation_and_clears_rows(monkeypatch, tmp_path):
    db_path = tmp_path / "settings-usage.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _session(engine)
    with UnitOfWork(engine) as uow:
        uow.session.add(ApiUsage(model_name="model", input_tokens=1, output_tokens=1, cost=0.25))
        uow.commit()

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        rejected = _post(client, session, "/admin/settings/usage/reset")
        accepted = _post(client, session, "/admin/settings/usage/reset", {"confirm": "reset"})

    assert rejected.status_code == 400
    assert "Confirm the reset" in rejected.text
    assert accepted.status_code == 200
    assert "Usage logs cleared." in accepted.text


def test_settings_retention_requires_matching_confirmation(monkeypatch, tmp_path):
    db_path = tmp_path / "settings-retention.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _session(engine)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        rejected = _post(
            client, session, "/admin/settings/retention/audit", {"confirm": "telemetry"}
        )
        accepted = _post(client, session, "/admin/settings/retention/audit", {"confirm": "audit"})

    assert rejected.status_code == 400
    assert accepted.status_code == 200
    assert "expired audit events" in accepted.text


def test_asset_version_from_env_sources():
    explicit = WebSettings.from_env(
        {
            "WEB_PUBLIC_ORIGIN": "http://127.0.0.1:8080",
            "WEB_ASSET_VERSION": "abc123",
            "RAILWAY_GIT_COMMIT_SHA": "deadbeefdeadbeef",
        }
    )
    assert explicit.asset_version == "abc123"

    railway = WebSettings.from_env(
        {
            "WEB_PUBLIC_ORIGIN": "http://127.0.0.1:8080",
            "RAILWAY_GIT_COMMIT_SHA": "deadbeefdeadbeef",
        }
    )
    assert railway.asset_version == "deadbeefdead"

    invalid = WebSettings.from_env(
        {
            "WEB_PUBLIC_ORIGIN": "http://127.0.0.1:8080",
            "WEB_ASSET_VERSION": "bad token!",
        }
    )
    assert invalid.asset_version == "dev"

    default = WebSettings.from_env({"WEB_PUBLIC_ORIGIN": "http://127.0.0.1:8080"})
    assert default.asset_version == "dev"


def _age_sign_in(engine, session, *, minutes: int) -> None:
    from datetime import datetime, timedelta

    from core.database import WebSession

    with UnitOfWork(engine) as uow:
        row = uow.session.get(WebSession, session.id)
        row.recently_authenticated_at = datetime.utcnow() - timedelta(minutes=minutes)
        uow.commit()


def test_admin_actions_require_a_recent_sign_in(monkeypatch, tmp_path):
    db_path = tmp_path / "settings-recent-auth.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _session(engine)
    _age_sign_in(engine, session, minutes=16)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get("/admin/settings")
        htmx = _post(client, session, "/admin/settings/retention/audit", {"confirm": "audit"})
        browser = client.post(
            "/admin/settings/usage/reset",
            data={"_csrf": session.csrf_token, "confirm": "reset"},
            headers={"X-CSRF-Token": session.csrf_token, "Accept": "text/html"},
            follow_redirects=False,
        )
        machine = client.post(
            "/admin/settings/users/1/approve",
            data={"_csrf": session.csrf_token},
            headers={"X-CSRF-Token": session.csrf_token, "Accept": "application/json"},
        )

    assert page.status_code == 200
    # No Google client in these settings, so re-sign-in goes to the sign-in page.
    assert htmx.status_code == 401
    assert htmx.headers["HX-Redirect"].startswith("/?next=")
    assert "reauth=1" in htmx.headers["HX-Redirect"]
    assert browser.status_code == 303
    assert browser.headers["location"].startswith("/?next=")
    assert machine.status_code == 403
    assert machine.json()["error_code"] == "auth.reauthentication_required"


def test_admin_actions_allowed_within_recent_sign_in_window(monkeypatch, tmp_path):
    db_path = tmp_path / "settings-recent-auth-ok.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _session(engine)
    _age_sign_in(engine, session, minutes=14)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = _post(client, session, "/admin/settings/retention/audit", {"confirm": "audit"})

    assert response.status_code == 200
    assert "expired audit events" in response.text


def test_stale_admin_is_sent_to_google_sign_in_when_google_is_configured(monkeypatch, tmp_path):
    db_path = tmp_path / "settings-recent-auth-google.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _session(engine)
    _age_sign_in(engine, session, minutes=16)
    settings = WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
        google_client_id="google-client-id",
        google_client_secret="google-client-secret",
        google_redirect_uri="http://testserver/auth/callback",
    )

    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = _post(client, session, "/admin/settings/retention/audit", {"confirm": "audit"})

    assert response.status_code == 401
    assert response.headers["HX-Redirect"].startswith("/auth/login?next=")
    assert "reauth=1" in response.headers["HX-Redirect"]


def test_local_admin_can_renew_a_stale_sign_in(monkeypatch, tmp_path):
    from core.database import WebSession

    db_path = tmp_path / "settings-recent-auth-local.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    init_db(str(db_path))
    settings = WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
        local_password="local-secret",
    )

    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        csrf = client.get("/").cookies.get("coi_login_csrf")
        client.post(
            "/auth/local-login",
            data={"_csrf": csrf, "password": "local-secret", "next": "/admin/settings"},
            follow_redirects=False,
        )
        engine = client.app.state.runtime.engine
        with UnitOfWork(engine) as uow:
            first = uow.session.query(WebSession).one()
            first.recently_authenticated_at = first.recently_authenticated_at.replace(
                year=first.recently_authenticated_at.year - 1
            )
            uow.commit()

        signed_in_gate = client.get("/", follow_redirects=False)
        reauth_gate = client.get("/?next=/admin/settings&reauth=1")
        renewed = client.post(
            "/auth/local-login",
            data={
                "_csrf": client.cookies.get("coi_login_csrf"),
                "password": "local-secret",
                "next": "/admin/settings",
            },
            follow_redirects=False,
        )
        with UnitOfWork(engine) as uow:
            newest = uow.session.query(WebSession).order_by(WebSession.id.desc()).first()
            csrf_token = newest.csrf_token
        response = client.post(
            "/admin/settings/retention/audit",
            data={"_csrf": csrf_token, "confirm": "audit"},
            headers={"X-CSRF-Token": csrf_token, "HX-Request": "true"},
        )

    assert signed_in_gate.status_code == 303
    assert reauth_gate.status_code == 200
    assert "Confirm it" in reauth_gate.text
    assert 'action="/auth/local-login"' in reauth_gate.text
    assert renewed.status_code == 303
    assert response.status_code == 200
