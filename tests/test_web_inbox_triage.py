"""HTTP contract for the inbox triage review page: access, rendering and verdicts."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from core.application.inbox_triage.contracts import InboxMessage
from core.application.web_sessions import WebSessionService
from core.database import AppUser, init_db
from core.inbox_triage_models import InboxTriageMessage
from core.platform.unit_of_work import UnitOfWork
from tests.agent_support import seed_policies
from tests.test_inbox_triage import FakeExtractor, FakeGate, FakeReader
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter
from web.settings import WebSettings

MAILBOX = "sales@example.com"


def _settings() -> WebSettings:
    return WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
    )


def _user(engine, role: str):
    with UnitOfWork(engine) as uow:
        user = AppUser(email=f"{role}@example.com", role=role, status="approved")
        uow.session.add(user)
        uow.session.flush()
        created = WebSessionService(uow.session).create(int(user.id))
        uow.commit()
        return created


def _message(message_id: str, subject: str) -> InboxMessage:
    return InboxMessage(
        message_id=message_id,
        thread_id=f"thread-{message_id}",
        received_at=datetime.utcnow() - timedelta(minutes=3),
        sender="broker@example.com",
        subject=subject,
        body="Please send a COI.",
    )


@pytest.fixture
def app_env(monkeypatch, tmp_path):
    db_path = tmp_path / "inbox-web.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("INBOX_TRIAGE_ENABLED", "true")
    monkeypatch.setenv("INBOX_TRIAGE_MAILBOX", MAILBOX)
    monkeypatch.setenv("JEV_API_KEY", "test-key")
    engine = init_db(str(db_path))
    seed_policies(engine)
    return engine


@pytest.fixture
def client(app_env):
    client = TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter()))
    client.__enter__()
    reader = FakeReader(
        {
            "m1": _message("m1", "COI for Acme Logistics"),
            "m2": _message("m2", "Lunch on Friday"),
        }
    )
    client.app.state.runtime.inbox_triage_providers = (
        lambda credentials: reader,
        FakeGate({"m1": 0.93, "m2": 0.02}),
        FakeExtractor(),
    )
    try:
        yield client
    finally:
        client.__exit__(None, None, None)


def _poll(client) -> None:
    from tests.test_inbox_triage import FakeStore

    service = client.app.state.runtime.inbox_triage()
    service.credential_store = FakeStore()
    assert service.poll_once().coi == 1


def _row_id(engine, message_id: str) -> int:
    with UnitOfWork(engine) as uow:
        return int(
            uow.session.query(InboxTriageMessage.id).filter_by(gmail_message_id=message_id).scalar()
        )


def test_operators_cannot_open_the_page_and_admins_see_the_nav_item(app_env, client):
    operator = _user(app_env, "operator")
    client.cookies.set("coi_session", operator.raw_token)
    assert client.get("/admin/inbox-triage").status_code == 403
    assert "/admin/inbox-triage" not in client.get("/dashboard").text

    admin = _user(app_env, "admin")
    client.cookies.set("coi_session", admin.raw_token)
    assert 'href="/admin/inbox-triage"' in client.get("/dashboard").text


def test_page_lists_flagged_requests_with_match_and_precheck(app_env, client):
    admin = _user(app_env, "admin")
    client.cookies.set("coi_session", admin.raw_token)
    empty = client.get("/admin/inbox-triage")
    assert empty.status_code == 200
    assert "No emails here yet." in empty.text
    # Google OAuth is not configured in this test, so Connect is replaced by setup text.
    assert "GOOGLE_OAUTH_CLIENT_ID" in empty.text

    _poll(client)
    page = client.get("/admin/inbox-triage")
    assert "COI for Acme Logistics" in page.text
    assert "Lunch on Friday" not in page.text
    assert "Matched by policy number" in page.text
    assert "9300217157" in page.text
    assert "Expires within 30 days" in page.text
    assert "https://mail.google.com/mail/?authuser=sales@example.com#all/thread-m1" in page.text

    everything = client.get("/admin/inbox-triage?view=all&page=x")
    assert "Lunch on Friday" in everything.text
    assert client.get("/admin/inbox-triage?view=nope").status_code == 200


def test_verdicts_swap_the_row_and_refuse_bad_answers(app_env, client):
    admin = _user(app_env, "admin")
    client.cookies.set("coi_session", admin.raw_token)
    _poll(client)
    row_id = _row_id(app_env, "m1")
    url = f"/admin/inbox-triage/messages/{row_id}/review"
    headers = {"X-CSRF-Token": admin.csrf_token, "Origin": "http://testserver"}

    assert client.post(url, data={"field": "is_coi", "value": "yes"}).status_code == 403  # no CSRF

    early = client.post(
        url, data={"field": "details_ok", "value": "yes"}, headers={**headers, "HX-Request": "true"}
    )
    assert early.status_code == 422
    assert "Mark it as a COI request" in early.text

    swapped = client.post(
        url, data={"field": "is_coi", "value": "yes"}, headers={**headers, "HX-Request": "true"}
    )
    assert swapped.status_code == 200
    assert f'id="triage-row-{row_id}"' in swapped.text
    assert "Details right?" in swapped.text
    assert "<html" not in swapped.text

    plain = client.post(
        url,
        data={"field": "details_ok", "value": "yes", "view": "all", "page": "2"},
        headers=headers,
        follow_redirects=False,
    )
    assert plain.status_code == 303
    assert plain.headers["location"] == "/admin/inbox-triage?view=all&page=2"
    with UnitOfWork(app_env) as uow:
        row = uow.session.get(InboxTriageMessage, row_id)
        assert (row.review_is_coi, row.review_details_ok) == (True, True)

    page = client.get("/admin/inbox-triage")
    assert "100%" in page.text  # precision and details right


def test_check_now_runs_inline_and_reports_counts(app_env, client):
    admin = _user(app_env, "admin")
    client.cookies.set("coi_session", admin.raw_token)
    headers = {"X-CSRF-Token": admin.csrf_token, "Origin": "http://testserver"}
    response = client.post("/admin/inbox-triage/check", headers=headers, follow_redirects=False)
    assert response.status_code == 303
    # No Google OAuth client is configured, so the inline run cannot read the mailbox.
    assert response.headers["location"] == "/admin/inbox-triage?check=not_configured"
    page = client.get(response.headers["location"])
    assert "Inbox triage needs Google OAuth settings" in page.text


def test_connect_needs_oauth_settings_and_disconnect_needs_confirmation(app_env, client):
    admin = _user(app_env, "admin")
    client.cookies.set("coi_session", admin.raw_token)
    headers = {"X-CSRF-Token": admin.csrf_token, "Origin": "http://testserver"}
    connect = client.post("/admin/inbox-triage/connect", headers=headers, follow_redirects=False)
    assert connect.headers["location"] == "/admin/inbox-triage?mailbox=unconfigured"
    disconnect = client.post(
        "/admin/inbox-triage/disconnect", data={}, headers=headers, follow_redirects=False
    )
    assert disconnect.headers["location"] == "/admin/inbox-triage?mailbox=confirmation_required"
    cancelled = client.get(
        "/admin/inbox-triage/callback?error=access_denied", follow_redirects=False
    )
    assert cancelled.headers["location"] == "/admin/inbox-triage?mailbox=unconfigured"
    page = client.get("/admin/inbox-triage?mailbox=wrong_account&check=failed&code=<script>")
    assert "Sign in as the shared mailbox itself" in page.text
    assert "The check failed." in page.text
    assert "(&lt;script&gt;)" not in page.text


def test_connect_sends_the_admin_to_google_as_the_mailbox(app_env, monkeypatch):
    from cryptography.fernet import Fernet

    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", "client-id.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_SECRET", "secret")
    monkeypatch.setenv("GMAIL_TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv(
        "INBOX_TRIAGE_OAUTH_REDIRECT_URI", "http://testserver/admin/inbox-triage/callback"
    )
    client = TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter()))
    with client:
        admin = _user(app_env, "admin")
        client.cookies.set("coi_session", admin.raw_token)
        headers = {"X-CSRF-Token": admin.csrf_token, "Origin": "http://testserver"}
        page = client.get("/admin/inbox-triage")
        assert "Connect sales@example.com" in page.text
        response = client.post(
            "/admin/inbox-triage/connect", headers=headers, follow_redirects=False
        )
        assert response.status_code == 303
        location = response.headers["location"]
        assert location.startswith("https://accounts.google.com/")
        assert "login_hint=sales%40example.com" in location
        assert "gmail.readonly" in location
        assert "gmail.compose" not in location
        failed = client.get(
            "/admin/inbox-triage/callback?code=abc&state=unknown", follow_redirects=False
        )
        assert failed.headers["location"] == "/admin/inbox-triage?mailbox=callback_failed"
