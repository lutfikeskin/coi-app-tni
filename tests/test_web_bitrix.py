from __future__ import annotations

from datetime import datetime, timezone

from fastapi.testclient import TestClient

from core.application.bitrix_sync import BITRIX_PREMIUM_INTEGRATION, BitrixSyncResult, RUNNING
from core.application.web_sessions import WebSessionService
from core.database import AppUser, IntegrationSyncRun, init_db
from core.platform.unit_of_work import UnitOfWork
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter
from web.settings import WebSettings

WEBHOOK_SECRET = "https://example.bitrix24.com/rest/1/secret-token-abc/"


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


def test_anonymous_bitrix_page_is_unauthorized(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "bitrix-anon.db"))

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        response = client.get("/admin/bitrix-premiums")

    assert response.status_code == 401
    assert response.json()["error_code"] == "auth.unauthorized"


def test_operator_bitrix_page_is_forbidden(monkeypatch, tmp_path):
    db_path = tmp_path / "bitrix-forbidden.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _session(init_db(str(db_path)), role="user", email="operator@example.com")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.get("/admin/bitrix-premiums")

    assert response.status_code == 403
    assert response.json()["error_code"] == "auth.missing_capability"


def test_admin_bitrix_page_shows_status_without_webhook_secret(monkeypatch, tmp_path):
    db_path = tmp_path / "bitrix-status.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("BITRIX_WEBHOOK_URL", WEBHOOK_SECRET)
    monkeypatch.setenv("BITRIX_AUTO_SYNC", "1")
    session = _session(init_db(str(db_path)), role="admin", email="admin@example.com")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.get("/admin/bitrix-premiums")

    assert response.status_code == 200
    assert "Sync status" in response.text
    assert "Configured" in response.text
    assert "Enabled" in response.text
    assert "Sync now" in response.text
    assert "Never run" in response.text
    assert WEBHOOK_SECRET not in response.text
    assert "secret-token-abc" not in response.text
    assert "Preview, CSV export" in response.text


def test_sync_now_rejects_missing_csrf(monkeypatch, tmp_path):
    db_path = tmp_path / "bitrix-csrf.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _session(init_db(str(db_path)), role="admin", email="admin@example.com")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.post("/admin/bitrix-premiums/sync", data={})

    assert response.status_code == 403
    assert response.json()["error_code"] == "csrf.invalid"


def test_sync_now_without_webhook_shows_notice(monkeypatch, tmp_path):
    db_path = tmp_path / "bitrix-no-webhook.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.delenv("BITRIX_WEBHOOK_URL", raising=False)
    session = _session(init_db(str(db_path)), role="admin", email="admin@example.com")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.post(
            "/admin/bitrix-premiums/sync",
            data={"_csrf": session.csrf_token},
            headers={"X-CSRF-Token": session.csrf_token},
        )

    assert response.status_code == 200
    assert "Bitrix webhook URL is not configured." in response.text
    assert "Not configured" in response.text


def test_sync_now_htmx_shows_success_notice(monkeypatch, tmp_path):
    db_path = tmp_path / "bitrix-sync-ok.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("BITRIX_WEBHOOK_URL", WEBHOOK_SECRET)
    session = _session(init_db(str(db_path)), role="admin", email="admin@example.com")

    result = BitrixSyncResult(
        run_id=1,
        status="success",
        fetched=12,
        auto_matched=4,
        updated=3,
        unchanged=1,
        skipped_protected=2,
        protected_mismatch=0,
        metadata_updated=1,
        needs_review=0,
        no_match=5,
        failed=0,
        messages=[],
    )
    monkeypatch.setattr(
        "web.routes.bitrix.run_bitrix_sync_once",
        lambda runtime, engine: result,
    )

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.post(
            "/admin/bitrix-premiums/sync",
            data={"_csrf": session.csrf_token},
            headers={"X-CSRF-Token": session.csrf_token, "HX-Request": "true"},
        )

    assert response.status_code == 200
    assert 'id="bitrix-sync-status"' in response.text
    assert "Sync success: fetched=12, updated=3" in response.text
    assert WEBHOOK_SECRET not in response.text
    assert "<html" not in response.text.lower()


def test_sync_now_blocks_active_run(monkeypatch, tmp_path):
    db_path = tmp_path / "bitrix-active.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("BITRIX_WEBHOOK_URL", WEBHOOK_SECRET)
    engine = init_db(str(db_path))
    session = _session(engine, role="admin", email="admin@example.com")

    called = {"value": False}

    def _should_not_run(runtime, engine_arg):
        called["value"] = True
        raise AssertionError("run_bitrix_sync_once should not be called")

    monkeypatch.setattr("web.routes.bitrix.run_bitrix_sync_once", _should_not_run)

    with UnitOfWork(engine) as uow:
        uow.session.add(
            IntegrationSyncRun(
                integration=BITRIX_PREMIUM_INTEGRATION,
                started_at=datetime.now(timezone.utc).replace(tzinfo=None),
                status=RUNNING,
                fetched=0,
                auto_matched=0,
                updated=0,
                unchanged=0,
                skipped_protected=0,
                needs_review=0,
                no_match=0,
                failed=0,
            )
        )
        uow.commit()

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.post(
            "/admin/bitrix-premiums/sync",
            data={"_csrf": session.csrf_token},
            headers={"X-CSRF-Token": session.csrf_token, "HX-Request": "true"},
        )

    assert response.status_code == 409
    assert "already running" in response.text
    assert "Sync running" in response.text
    assert called["value"] is False
