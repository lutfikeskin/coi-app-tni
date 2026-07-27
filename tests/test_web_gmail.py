from __future__ import annotations

from urllib.parse import parse_qs, urlparse

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from core.application.auth_workflow import AuthWorkflowService, GmailAuthorizationResult
from core.application.web_sessions import WebSessionService
from core.database import AppUser, GmailOAuthCredential, OAuthState, WebSession, init_db
from core.gmail_service import GmailDraftError, consume_oauth_state, create_oauth_state
from core.platform.unit_of_work import UnitOfWork
from web.app import create_app
from web.routes.gmail import safe_gmail_return
from web.security.rate_limit import MemoryRateLimiter
from web.settings import WebSettings


def _settings(*, configured: bool = True) -> WebSettings:
    return WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
        google_client_id="gmail-client-id" if configured else "",
        google_client_secret="gmail-client-secret" if configured else "",
        gmail_redirect_uri="http://testserver/gmail/callback" if configured else "",
        gmail_token_encryption_key=(Fernet.generate_key().decode("ascii") if configured else ""),
    )


def test_gmail_return_allowlist_accepts_react_shell_only():
    assert safe_gmail_return("/app") == "/app"
    assert safe_gmail_return("/app/dashboard") == "/dashboard"


def _identity_session(engine, *, email: str = "operator@example.com"):
    with UnitOfWork(engine) as uow:
        user = AppUser(
            email=email,
            role="user",
            status="approved",
            google_subject="google-subject-1",
            google_issuer="https://accounts.google.com",
        )
        uow.session.add(user)
        uow.session.flush()
        user_id = int(user.id)
        created = WebSessionService(uow.session).create(user_id)
        uow.commit()
        return user_id, created


def test_gmail_status_reports_unconfigured(monkeypatch, tmp_path):
    db_path = tmp_path / "gmail-unconfigured.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    _, session = _identity_session(init_db(str(db_path)))

    with TestClient(create_app(_settings(configured=False), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.get("/gmail/status")

    assert response.status_code == 200
    assert "Gmail not configured" in response.text
    assert "refresh_token" not in response.text


def test_gmail_connect_binds_state_to_user_and_session(monkeypatch, tmp_path):
    db_path = tmp_path / "gmail-connect.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    user_id, session = _identity_session(engine)
    settings = _settings()

    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.post(
            "/gmail/connect?return_to=/coi/create",
            data={"_csrf": session.csrf_token},
            follow_redirects=False,
        )

    assert response.status_code == 303
    query = parse_qs(urlparse(response.headers["location"]).query)
    assert "gmail.compose" in query["scope"][0]
    with UnitOfWork(engine) as uow:
        state = uow.session.query(OAuthState).one()
        assert state.app_user_id == user_id
        assert state.web_session_id == session.id
        assert state.redirect_after == "/coi/create"
        assert state.code_verifier


def test_gmail_oauth_state_rejects_wrong_user_or_web_session(tmp_path):
    engine = init_db(str(tmp_path / "gmail-state-binding.db"))
    user_id, session = _identity_session(engine)
    with UnitOfWork(engine) as uow:
        create_oauth_state(
            uow.session,
            state="bound-state",
            email="operator@example.com",
            app_user_id=user_id,
            web_session_id=session.id,
        )

    with UnitOfWork(engine) as uow:
        try:
            consume_oauth_state(
                uow.session,
                state="bound-state",
                app_user_id=user_id + 1,
                web_session_id=session.id,
            )
        except GmailDraftError:
            pass
        else:
            raise AssertionError("OAuth state accepted the wrong user")

    with UnitOfWork(engine) as uow:
        try:
            consume_oauth_state(
                uow.session,
                state="bound-state",
                app_user_id=user_id,
                web_session_id=session.id + 1,
            )
        except GmailDraftError:
            pass
        else:
            raise AssertionError("OAuth state accepted the wrong web session")


def test_gmail_connect_rejects_local_identity(monkeypatch, tmp_path):
    db_path = tmp_path / "gmail-local.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    with UnitOfWork(engine) as uow:
        user = AppUser(email="local@example.com", role="admin", status="approved")
        uow.session.add(user)
        uow.session.flush()
        session = WebSessionService(uow.session).create(int(user.id))
        uow.commit()

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.post(
            "/gmail/connect",
            data={"_csrf": session.csrf_token},
            follow_redirects=False,
        )

    assert response.status_code == 303
    assert response.headers["location"] == "/dashboard?gmail=identity_unavailable"


def test_gmail_callback_cannot_issue_application_session(monkeypatch, tmp_path):
    db_path = tmp_path / "gmail-callback.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    _, session = _identity_session(engine)
    settings = _settings()

    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        connect = client.post(
            "/gmail/connect",
            data={"_csrf": session.csrf_token},
            follow_redirects=False,
        )
        state = parse_qs(urlparse(connect.headers["location"]).query)["state"][0]

        def fake_store(self, **kwargs):
            return GmailAuthorizationResult(
                credentials={},
                identity={"email": "operator@example.com", "sub": "google-subject-1"},
                redirect_after="/dashboard",
            )

        monkeypatch.setattr(AuthWorkflowService, "store_gmail_authorization", fake_store)
        callback = client.get(
            f"/gmail/callback?code=test-code&state={state}",
            follow_redirects=False,
        )

    assert callback.status_code == 303
    assert callback.headers["location"] == "/dashboard?gmail=connected"
    assert "coi_session=" not in callback.headers.get("set-cookie", "")
    with UnitOfWork(engine) as uow:
        assert uow.session.query(WebSession).count() == 1


def test_connected_status_and_disconnect(monkeypatch, tmp_path):
    db_path = tmp_path / "gmail-disconnect.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    user_id, session = _identity_session(engine)
    settings = _settings()
    with UnitOfWork(engine) as uow:
        uow.session.add(
            GmailOAuthCredential(
                app_user_id=user_id,
                authorized_email="operator@example.com",
                google_subject="google-subject-1",
                encrypted_refresh_token=b"encrypted",
                granted_scopes=["https://www.googleapis.com/auth/gmail.compose"],
            )
        )
        uow.commit()

    def fake_disconnect(self, **kwargs):
        row = self.session.query(GmailOAuthCredential).filter_by(app_user_id=user_id).one_or_none()
        if row is not None:
            self.session.delete(row)
        return True

    monkeypatch.setattr(AuthWorkflowService, "disconnect_gmail", fake_disconnect)
    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        status = client.get("/gmail/status")
        disconnected = client.post(
            "/gmail/disconnect",
            data={
                "_csrf": session.csrf_token,
                "confirm": "disconnect",
                "return_to": "/dashboard",
            },
            follow_redirects=False,
        )

    assert "Connected as operator@example.com" in status.text
    assert disconnected.status_code == 303
    assert disconnected.headers["location"] == "/dashboard?gmail=disconnected"
    with UnitOfWork(engine) as uow:
        assert uow.session.query(GmailOAuthCredential).count() == 0
        assert uow.session.query(WebSession).count() == 1
