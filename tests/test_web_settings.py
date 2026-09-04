from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from core.application.backup_service import BackupService, PreparedBackup
from core.application.prepared_backup_store import PreparedBackupStore
from core.application.web_sessions import WebSessionService
from core.database import ApiUsage, AppUser, AuditEvent, init_db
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

    with TestClient(create_app(_settings(gemini_api_key="private-key"), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", operator.raw_token)
        assert client.get("/admin/settings").status_code == 403
        client.cookies.set("coi_session", admin.raw_token)
        response = client.get("/admin/settings")

    assert response.status_code == 200
    for section in ("Users", "Extraction", "Usage", "Retention", "Backup"):
        assert f">{section}<" in response.text
    assert "Configured" in response.text
    assert "private-key" not in response.text
    assert 'type="password"' not in response.text
    assert "Import" not in response.text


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
        rejected = _post(client, session, "/admin/settings/retention/audit", {"confirm": "telemetry"})
        accepted = _post(client, session, "/admin/settings/retention/audit", {"confirm": "audit"})

    assert rejected.status_code == 400
    assert accepted.status_code == 200
    assert "expired audit events" in accepted.text


def test_prepared_backup_store_is_session_bound_and_expires(tmp_path):
    path = tmp_path / "backup.zip"
    path.write_bytes(b"zip")
    store = PreparedBackupStore(ttl=timedelta(minutes=1))
    now = datetime.utcnow()
    entry = store.put(1, path=path, filename="backup.zip", size_bytes=3, created_at="now", now=now)

    assert store.get(2, token=entry.token, now=now) is None
    assert store.get(1, token="wrong", now=now) is None
    assert store.get(1, token=entry.token, now=now) == entry
    assert store.get(1, token=entry.token, now=now + timedelta(minutes=2)) is None
    assert not path.exists()


def test_settings_backup_prepare_downloads_once_and_audits(monkeypatch, tmp_path):
    db_path = tmp_path / "settings-backup.db"
    backup_path = tmp_path / "prepared.zip"
    backup_path.write_bytes(b"safe-zip")
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _session(engine)

    def prepare(self, **kwargs):
        return PreparedBackup(backup_path, "app-backup.zip", 8, "20260903_120000")

    monkeypatch.setattr(BackupService, "prepare_unified_backup_file", prepare)
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        prepared = _post(client, session, "/admin/settings/backup/prepare")
        stored = client.app.state.prepared_backup_store.get(session.id)
        response = client.get(f"/admin/settings/backup/{stored.token}/download")
        repeated = client.get(f"/admin/settings/backup/{stored.token}/download")

    assert prepared.status_code == 200
    assert "Backup prepared" in prepared.text
    assert response.status_code == 200 and response.content == b"safe-zip"
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert repeated.status_code == 404
    with UnitOfWork(engine) as uow:
        assert uow.session.query(AuditEvent).filter_by(action="admin.backup_exported").count() == 1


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
