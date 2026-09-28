from __future__ import annotations

import json
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from core.database import (
    AppUser,
    AuditEvent,
    GmailOAuthCredential,
    WebAuthAttempt,
    WebSession,
    init_db,
)
from core.platform.unit_of_work import UnitOfWork
from web.app import create_app
from web.security.google_oidc import GoogleIdentity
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
    assert "Customer Account Hub" in response.text
    assert "Development password" in response.text
    assert "ayaz@truckersnational.com" in response.text
    assert "Dashboard" not in response.text
    assert response.cookies.get("coi_login_csrf")


def test_safe_return_target_rejects_external_redirect(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "auth-next.db"))

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        response = client.get("/?next=https://attacker.example/collect")

    assert 'name="next" value="/dashboard"' in response.text


def test_browser_html_request_redirects_to_sign_in(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "auth-html-unauth.db"))

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        response = client.get(
            "/dashboard",
            headers={"Accept": "text/html"},
            follow_redirects=False,
        )

    assert response.status_code == 303
    assert response.headers["location"] == "/?next=%2Fdashboard"
    assert "auth.unauthorized" not in response.text


def test_browser_navigation_fetch_metadata_redirects_to_sign_in(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "auth-nav-fetch.db"))

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        response = client.get(
            "/dashboard",
            headers={"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"},
            follow_redirects=False,
        )

    assert response.status_code == 303
    assert response.headers["location"] == "/?next=%2Fdashboard"


def test_expired_session_html_request_explains_sign_in_again(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "auth-html-expired.db"))

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", "expired-session-token")
        response = client.get(
            "/database/policies",
            headers={"Accept": "text/html"},
            follow_redirects=False,
        )
        sign_in = client.get(response.headers["location"])

    assert response.status_code == 303
    assert "error=session_expired" in response.headers["location"]
    assert "next=%2Fdatabase%2Fpolicies" in response.headers["location"]
    assert "Your session ended." in sign_in.text
    assert "Sign in again to continue." in sign_in.text


def test_htmx_unauthorized_uses_full_page_redirect_header(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "auth-htmx-unauth.db"))

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        response = client.get(
            "/database/policies",
            headers={"Accept": "text/html", "HX-Request": "true"},
        )

    assert response.status_code == 401
    assert response.headers["HX-Redirect"] == "/?next=%2Fdatabase%2Fpolicies"
    assert response.text == ""


def test_htmx_fragment_unauthorized_returns_to_current_page(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "auth-htmx-fragment.db"))

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        response = client.get(
            "/admin/evaluation-corpus/queue",
            headers={
                "Accept": "text/html",
                "HX-Request": "true",
                "HX-Current-URL": "http://testserver/admin/evaluation-corpus",
            },
        )

    assert response.status_code == 401
    assert response.headers["HX-Redirect"] == "/?next=%2Fadmin%2Fevaluation-corpus"


def test_expired_session_form_post_redirects_to_sign_in(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "auth-html-post.db"))

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", "expired-session-token")
        response = client.post(
            "/database/policies/1",
            headers={"Accept": "text/html"},
            follow_redirects=False,
        )

    assert response.status_code == 303
    assert "error=session_expired" in response.headers["location"]
    assert "next=%2Fdashboard" in response.headers["location"]
    assert "auth.unauthorized" not in response.text


def test_expired_session_form_post_returns_to_referrer_page(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "auth-html-post-referer.db"))

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", "expired-session-token")
        response = client.post(
            "/admin/settings/users/1/approve",
            headers={
                "Accept": "text/html",
                "Referer": "http://testserver/admin/settings",
            },
            follow_redirects=False,
        )

    assert response.status_code == 303
    assert "next=%2Fadmin%2Fsettings" in response.headers["location"]
    assert "approve" not in response.headers["location"]


def test_htmx_unauthorized_ignores_external_current_url(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "auth-htmx-external.db"))

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        response = client.get(
            "/admin/evaluation-corpus/queue",
            headers={
                "Accept": "text/html",
                "HX-Request": "true",
                "HX-Current-URL": "https://attacker.example/collect",
            },
        )

    assert response.status_code == 401
    assert response.headers["HX-Redirect"] == "/?next=%2Fdashboard"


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


def _google_settings() -> WebSettings:
    return WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
        google_client_id="google-client-id",
        google_client_secret="google-client-secret",
        google_redirect_uri="http://testserver/auth/callback",
    )


def test_google_login_creates_bound_pkce_attempt(monkeypatch, tmp_path):
    db_path = tmp_path / "auth-google-attempt.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))

    with TestClient(create_app(_google_settings(), rate_limiter=MemoryRateLimiter())) as client:
        response = client.get("/auth/login?next=/database", follow_redirects=False)

    assert response.status_code == 302
    redirect = urlparse(response.headers["location"])
    query = parse_qs(redirect.query)
    assert redirect.netloc == "accounts.google.com"
    assert query["scope"] == ["openid email profile"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["nonce"]
    assert response.cookies.get("coi_auth_attempt")

    engine = init_db(str(db_path))
    with UnitOfWork(engine) as uow:
        attempt = uow.session.query(WebAuthAttempt).one()
        assert attempt.return_to == "/database"
        assert str(attempt.state_hash) != query["state"][0]
        assert str(attempt.binding_hash) != response.cookies.get("coi_auth_attempt")


def test_google_callback_issues_approved_admin_session(monkeypatch, tmp_path):
    db_path = tmp_path / "auth-google-approved.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("ADMIN_EMAILS", "admin@example.com")

    async def fake_exchange(*args, **kwargs):
        return GoogleIdentity(
            email="admin@example.com",
            name="Admin User",
            subject="google-subject-1",
            issuer="https://accounts.google.com",
        )

    monkeypatch.setattr("web.routes.auth.exchange_google_callback", fake_exchange)
    with TestClient(create_app(_google_settings(), rate_limiter=MemoryRateLimiter())) as client:
        login = client.get("/auth/login?next=/dashboard", follow_redirects=False)
        state = parse_qs(urlparse(login.headers["location"]).query)["state"][0]
        callback = client.get(
            f"/auth/callback?code=test-code&state={state}",
            follow_redirects=False,
        )

    assert callback.status_code == 303
    assert callback.headers["location"] == "/dashboard"
    assert "coi_session=" in callback.headers["set-cookie"]

    engine = init_db(str(db_path))
    with UnitOfWork(engine) as uow:
        user = uow.session.query(AppUser).one()
        assert user.status == "approved"
        assert user.role == "admin"
        assert uow.session.query(WebSession).count() == 1
        assert uow.session.query(AuditEvent).filter_by(action="auth.login").count() == 1
        assert uow.session.query(AuditEvent).filter_by(action="user.auto_approved").count() == 1


def test_google_callback_renders_pending_without_session(monkeypatch, tmp_path):
    db_path = tmp_path / "auth-google-pending.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.delenv("ADMIN_EMAILS", raising=False)
    monkeypatch.delenv("AUTO_APPROVED_DOMAINS", raising=False)

    async def fake_exchange(*args, **kwargs):
        return GoogleIdentity(
            email="external@example.net",
            name="External User",
            subject="google-subject-2",
            issuer="https://accounts.google.com",
        )

    monkeypatch.setattr("web.routes.auth.exchange_google_callback", fake_exchange)
    with TestClient(create_app(_google_settings(), rate_limiter=MemoryRateLimiter())) as client:
        login = client.get("/auth/login", follow_redirects=False)
        state = parse_qs(urlparse(login.headers["location"]).query)["state"][0]
        callback = client.get(f"/auth/callback?code=test-code&state={state}")

    assert callback.status_code == 202
    assert "Your access is pending" in callback.text
    assert "coi_session=" not in callback.headers.get("set-cookie", "")


def test_google_callback_rejects_replayed_state(monkeypatch, tmp_path):
    db_path = tmp_path / "auth-google-replay.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))

    async def fake_exchange(*args, **kwargs):
        return GoogleIdentity(
            email="external@example.net",
            name="External User",
            subject="google-subject-3",
            issuer="https://accounts.google.com",
        )

    monkeypatch.setattr("web.routes.auth.exchange_google_callback", fake_exchange)
    with TestClient(create_app(_google_settings(), rate_limiter=MemoryRateLimiter())) as client:
        login = client.get("/auth/login", follow_redirects=False)
        state = parse_qs(urlparse(login.headers["location"]).query)["state"][0]
        first = client.get(f"/auth/callback?code=test-code&state={state}")
        replay = client.get(f"/auth/callback?code=test-code&state={state}")

    assert first.status_code == 202
    assert replay.status_code == 400
    assert "invalid or expired" in replay.text


def test_google_login_reports_unconfigured_provider(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "auth-google.db"))

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        response = client.get("/auth/login", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/?error=google_unavailable"


def _google_gmail_settings() -> WebSettings:
    from cryptography.fernet import Fernet

    return WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
        google_client_id="google-client-id",
        google_client_secret="google-client-secret",
        google_redirect_uri="http://testserver/auth/callback",
        gmail_redirect_uri="http://testserver/gmail/callback",
        gmail_token_encryption_key=Fernet.generate_key().decode(),
    )


_GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.compose"


def _gmail_identity(**overrides) -> GoogleIdentity:
    values = {
        "email": "admin@example.com",
        "name": "Admin User",
        "subject": "google-subject-1",
        "issuer": "https://accounts.google.com",
        "access_token": "access-1",
        "refresh_token": "refresh-1",
        "granted_scopes": ("openid", "email", "profile", _GMAIL_SCOPE),
    }
    values.update(overrides)
    return GoogleIdentity(**values)


def _login_through_google(monkeypatch, settings, identity):
    async def fake_exchange(*args, **kwargs):
        return identity

    monkeypatch.setattr("web.routes.auth.exchange_google_callback", fake_exchange)
    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        login = client.get("/auth/login?next=/dashboard", follow_redirects=False)
        state = parse_qs(urlparse(login.headers["location"]).query)["state"][0]
        callback = client.get(
            f"/auth/callback?code=test-code&state={state}", follow_redirects=False
        )
        status = client.get("/gmail/status")
    return login, callback, status


def test_google_login_requests_gmail_consent_when_gmail_is_configured(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "auth-gmail-login.db"))

    with TestClient(
        create_app(_google_gmail_settings(), rate_limiter=MemoryRateLimiter())
    ) as client:
        response = client.get("/auth/login", follow_redirects=False)

    query = parse_qs(urlparse(response.headers["location"]).query)
    assert query["scope"] == [f"openid email profile {_GMAIL_SCOPE}"]
    assert query["access_type"] == ["offline"]
    assert query["include_granted_scopes"] == ["true"]
    # Consent is shown by Google only for scopes not yet granted.
    assert query["prompt"] == ["select_account"]


def test_google_callback_stores_gmail_grant_from_login_consent(monkeypatch, tmp_path):
    db_path = tmp_path / "auth-gmail-store.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("ADMIN_EMAILS", "admin@example.com")

    _login, callback, status = _login_through_google(
        monkeypatch, _google_gmail_settings(), _gmail_identity()
    )

    assert callback.status_code == 303
    assert "coi_session=" in callback.headers["set-cookie"]
    assert "Connected as admin@example.com" in status.text

    engine = init_db(str(db_path))
    with UnitOfWork(engine) as uow:
        row = uow.session.query(GmailOAuthCredential).one()
        assert row.authorized_email == "admin@example.com"
        assert row.google_subject == "google-subject-1"
        assert _GMAIL_SCOPE in row.granted_scopes
        assert b"refresh-1" not in row.encrypted_refresh_token
        events = uow.session.query(AuditEvent).filter_by(action="gmail.connect").all()
        assert [event.outcome for event in events] == ["success"]


def test_google_callback_without_new_grant_keeps_login_and_existing_state(monkeypatch, tmp_path):
    db_path = tmp_path / "auth-gmail-returning.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("ADMIN_EMAILS", "admin@example.com")

    # Returning user: Google repeats the scope but issues no refresh token.
    _login, callback, status = _login_through_google(
        monkeypatch, _google_gmail_settings(), _gmail_identity(refresh_token=None)
    )

    assert callback.status_code == 303
    assert "Gmail disconnected" in status.text
    engine = init_db(str(db_path))
    with UnitOfWork(engine) as uow:
        assert uow.session.query(GmailOAuthCredential).count() == 0
        assert uow.session.query(AuditEvent).filter_by(action="gmail.connect").count() == 0


def test_google_callback_declined_gmail_scope_still_signs_in(monkeypatch, tmp_path):
    db_path = tmp_path / "auth-gmail-declined.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("ADMIN_EMAILS", "admin@example.com")

    # The user unticked Gmail on the consent screen; Google may then omit the
    # refresh token too, which must still be recorded as a decline.
    _login, callback, status = _login_through_google(
        monkeypatch,
        _google_gmail_settings(),
        _gmail_identity(granted_scopes=("openid", "email", "profile"), refresh_token=None),
    )

    assert callback.status_code == 303
    assert "coi_session=" in callback.headers["set-cookie"]
    assert "Gmail disconnected" in status.text
    engine = init_db(str(db_path))
    with UnitOfWork(engine) as uow:
        assert uow.session.query(GmailOAuthCredential).count() == 0
        event = uow.session.query(AuditEvent).filter_by(action="gmail.connect").one()
        assert event.outcome == "failure"
        assert event.metadata_json["reason_code"] == "scope_not_granted"


def test_google_callback_keeps_gmail_grant_for_pending_user(monkeypatch, tmp_path):
    db_path = tmp_path / "auth-gmail-pending.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.delenv("ADMIN_EMAILS", raising=False)
    monkeypatch.delenv("AUTO_APPROVED_DOMAINS", raising=False)

    # Google issues the refresh token only with this first consent, so a
    # pending user's grant is kept for when an admin approves the account.
    _login, callback, _status = _login_through_google(
        monkeypatch, _google_gmail_settings(), _gmail_identity(email="new@example.net")
    )

    assert callback.status_code == 202
    assert "coi_session=" not in callback.headers.get("set-cookie", "")
    engine = init_db(str(db_path))
    with UnitOfWork(engine) as uow:
        row = uow.session.query(GmailOAuthCredential).one()
        assert row.authorized_email == "new@example.net"
        assert uow.session.query(AppUser).one().status == "pending"


def test_google_callback_gmail_store_failure_does_not_block_login(monkeypatch, tmp_path):
    db_path = tmp_path / "auth-gmail-store-failure.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("ADMIN_EMAILS", "admin@example.com")

    def broken_store(self, **kwargs):
        raise RuntimeError("encryption unavailable")

    monkeypatch.setattr(
        "core.application.auth_workflow.AuthWorkflowService.store_login_gmail_authorization",
        broken_store,
    )
    _login, callback, status = _login_through_google(
        monkeypatch, _google_gmail_settings(), _gmail_identity()
    )

    assert callback.status_code == 303
    assert "coi_session=" in callback.headers["set-cookie"]
    assert "Gmail disconnected" in status.text
    engine = init_db(str(db_path))
    with UnitOfWork(engine) as uow:
        event = uow.session.query(AuditEvent).filter_by(action="gmail.connect").one()
        assert event.outcome == "failure"


def test_google_reauth_login_requests_sign_in_age(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "auth-google-reauth.db"))

    with TestClient(create_app(_google_settings(), rate_limiter=MemoryRateLimiter())) as client:
        normal = client.get("/auth/login?next=/dashboard", follow_redirects=False)
        reauth = client.get("/auth/login?next=/admin/settings&reauth=1", follow_redirects=False)

    assert "claims" not in parse_qs(urlparse(normal.headers["location"]).query)
    claims = parse_qs(urlparse(reauth.headers["location"]).query)["claims"][0]
    assert json.loads(claims) == {"id_token": {"auth_time": {"essential": True}}}


def _signed_in_admin(engine):
    from core.application.web_sessions import WebSessionService

    with UnitOfWork(engine) as uow:
        user = AppUser(email="admin@example.com", role="admin", status="approved")
        uow.session.add(user)
        uow.session.flush()
        created = WebSessionService(uow.session).create(int(user.id))
        uow.commit()
        return created


def _reauth_callback(monkeypatch, tmp_path, name, authenticated_at):
    db_path = tmp_path / name
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("ADMIN_EMAILS", "admin@example.com")
    engine = init_db(str(db_path))
    existing = _signed_in_admin(engine)

    async def fake_exchange(*args, **kwargs):
        return GoogleIdentity(
            email="admin@example.com",
            name="Admin User",
            subject="google-subject-1",
            issuer="https://accounts.google.com",
            authenticated_at=authenticated_at,
        )

    monkeypatch.setattr("web.routes.auth.exchange_google_callback", fake_exchange)
    with TestClient(create_app(_google_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", existing.raw_token)
        login = client.get("/auth/login?next=/admin/settings&reauth=1", follow_redirects=False)
        state = parse_qs(urlparse(login.headers["location"]).query)["state"][0]
        callback = client.get(
            f"/auth/callback?code=test-code&state={state}",
            follow_redirects=False,
        )
    return engine, callback


def test_reauth_with_stale_google_sign_in_is_refused(monkeypatch, tmp_path):
    engine, callback = _reauth_callback(
        monkeypatch,
        tmp_path,
        "auth-reauth-stale.db",
        datetime.utcnow() - timedelta(hours=3),
    )

    assert callback.status_code == 403
    assert "Sign out of your Google account" in callback.text
    with UnitOfWork(engine) as uow:
        assert uow.session.query(WebSession).count() == 1


def test_reauth_with_fresh_google_sign_in_records_its_time(monkeypatch, tmp_path):
    signed_in_at = datetime.utcnow() - timedelta(minutes=2)
    engine, callback = _reauth_callback(monkeypatch, tmp_path, "auth-reauth-fresh.db", signed_in_at)

    assert callback.status_code == 303
    assert callback.headers["location"] == "/admin/settings"
    with UnitOfWork(engine) as uow:
        newest = uow.session.query(WebSession).order_by(WebSession.id.desc()).first()
        assert uow.session.query(WebSession).count() == 2
        assert abs((newest.recently_authenticated_at - signed_in_at).total_seconds()) < 1


def test_google_auth_time_claim_is_parsed_as_naive_utc():
    from web.security.google_oidc import _auth_time

    assert _auth_time(0) == datetime(1970, 1, 1)
    assert _auth_time("123") is None
    assert _auth_time(True) is None
    assert _auth_time(None) is None


def test_logout_tells_the_browser_to_clear_its_cache(monkeypatch, tmp_path):
    db_path = tmp_path / "auth-logout-cache.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    existing = _signed_in_admin(engine)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", existing.raw_token)
        response = client.post(
            "/auth/logout",
            data={"_csrf": existing.csrf_token},
            follow_redirects=False,
        )

    assert response.status_code == 303
    assert response.headers["Clear-Site-Data"] == '"cache"'


def test_google_callback_refuses_to_rebind_an_account_to_a_new_subject(monkeypatch, tmp_path):
    db_path = tmp_path / "auth-google-rebind.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("ADMIN_EMAILS", "admin@example.com")
    engine = init_db(str(db_path))
    with UnitOfWork(engine) as uow:
        uow.session.add(
            AppUser(
                email="admin@example.com",
                role="admin",
                status="approved",
                google_subject="google-subject-original",
                google_issuer="https://accounts.google.com",
            )
        )
        uow.commit()

    async def fake_exchange(*args, **kwargs):
        return GoogleIdentity(
            email="admin@example.com",
            name="Newcomer",
            subject="google-subject-newcomer",
            issuer="https://accounts.google.com",
        )

    monkeypatch.setattr("web.routes.auth.exchange_google_callback", fake_exchange)
    with TestClient(create_app(_google_settings(), rate_limiter=MemoryRateLimiter())) as client:
        login = client.get("/auth/login?next=/dashboard", follow_redirects=False)
        state = parse_qs(urlparse(login.headers["location"]).query)["state"][0]
        callback = client.get(
            f"/auth/callback?code=test-code&state={state}",
            follow_redirects=False,
        )

    assert callback.status_code == 403
    assert "linked to a different Google account" in callback.text
    assert "set-cookie" not in callback.headers or "coi_session=" not in callback.headers.get(
        "set-cookie", ""
    )
    with UnitOfWork(engine) as uow:
        user = uow.session.query(AppUser).one()
        assert user.google_subject == "google-subject-original"
        assert uow.session.query(WebSession).count() == 0
        failure = uow.session.query(AuditEvent).filter_by(action="auth.login").one()
        assert failure.outcome == "failure"
        assert failure.metadata_json["reason_code"] == "subject_mismatch"


def test_anonymous_sign_in_starts_are_rate_limited(monkeypatch, tmp_path):
    db_path = tmp_path / "auth-login-rate.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    settings = WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
        google_client_id="google-client-id",
        google_client_secret="google-client-secret",
        google_redirect_uri="http://testserver/auth/callback",
        auth_rate_limit=3,
    )

    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        statuses = [client.get("/auth/login", follow_redirects=False).status_code for _ in range(4)]
        limited = client.get("/auth/login", follow_redirects=False)

    assert statuses == [302, 302, 302, 429]
    assert limited.status_code == 429
    assert limited.json()["error_code"] == "rate_limit.exceeded"
    assert limited.headers["Retry-After"]
    with UnitOfWork(init_db(str(db_path))) as uow:
        assert uow.session.query(WebAuthAttempt).count() == 3


def test_login_without_auth_time_is_not_recent_when_the_claim_is_required(monkeypatch, tmp_path):
    db_path = tmp_path / "auth-require-auth-time.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("ADMIN_EMAILS", "admin@example.com")
    settings = WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
        google_client_id="google-client-id",
        google_client_secret="google-client-secret",
        google_redirect_uri="http://testserver/auth/callback",
        require_google_auth_time=True,
    )

    async def fake_exchange(*args, **kwargs):
        return GoogleIdentity(
            email="admin@example.com",
            name="Admin User",
            subject="google-subject-1",
            issuer="https://accounts.google.com",
            authenticated_at=None,
        )

    monkeypatch.setattr("web.routes.auth.exchange_google_callback", fake_exchange)
    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        login = client.get("/auth/login?next=/dashboard", follow_redirects=False)
        state = parse_qs(urlparse(login.headers["location"]).query)["state"][0]
        callback = client.get(
            f"/auth/callback?code=test-code&state={state}", follow_redirects=False
        )

    assert callback.status_code == 303
    with UnitOfWork(init_db(str(db_path))) as uow:
        session = uow.session.query(WebSession).one()
        age = datetime.utcnow() - session.recently_authenticated_at
        assert age > timedelta(minutes=settings.recent_auth_minutes)


def test_step_up_without_auth_time_is_refused_when_the_claim_is_required(monkeypatch, tmp_path):
    db_path = tmp_path / "auth-require-auth-time-reauth.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("ADMIN_EMAILS", "admin@example.com")
    engine = init_db(str(db_path))
    existing = _signed_in_admin(engine)
    settings = WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
        google_client_id="google-client-id",
        google_client_secret="google-client-secret",
        google_redirect_uri="http://testserver/auth/callback",
        require_google_auth_time=True,
    )

    async def fake_exchange(*args, **kwargs):
        return GoogleIdentity(
            email="admin@example.com",
            name="Admin User",
            subject="google-subject-1",
            issuer="https://accounts.google.com",
            authenticated_at=None,
        )

    monkeypatch.setattr("web.routes.auth.exchange_google_callback", fake_exchange)
    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", existing.raw_token)
        login = client.get("/auth/login?next=/admin/settings&reauth=1", follow_redirects=False)
        state = parse_qs(urlparse(login.headers["location"]).query)["state"][0]
        callback = client.get(
            f"/auth/callback?code=test-code&state={state}", follow_redirects=False
        )

    assert callback.status_code == 403
    assert "Session age claims" in callback.text
    with UnitOfWork(engine) as uow:
        assert uow.session.query(WebSession).count() == 1
