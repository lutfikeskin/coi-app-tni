from __future__ import annotations

from datetime import datetime, timezone
from io import BytesIO

from fastapi.testclient import TestClient
from pypdf import PdfWriter

from core.application.web_sessions import WebSessionService
from core.database import AppUser, ExtractionRun, init_db
from core.platform.unit_of_work import UnitOfWork
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter
from web.settings import WebSettings


def _settings(**overrides) -> WebSettings:
    values = {
        "environment": "development",
        "public_origin": "http://testserver",
        "allowed_hosts": ("testserver",),
        "gemini_api_key": "test-key",
        "react_enabled_workflows": ("foundation", "process-policies"),
        "extraction_jobs_inline_enabled": True,
    }
    values.update(overrides)
    return WebSettings(**values)


def _session(engine, *, role: str = "user", email: str = "api-process@example.com"):
    with UnitOfWork(engine) as uow:
        user = AppUser(email=email, role=role, status="approved")
        uow.session.add(user)
        uow.session.flush()
        created = WebSessionService(uow.session).create(int(user.id))
        uow.commit()
        return created


def _blank_pdf() -> bytes:
    buffer = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.write(buffer)
    return buffer.getvalue()


def _patch_extraction(monkeypatch):
    def _patched(
        self,
        file_bytes,
        api_key,
        status_callback=None,
        force_refresh=False,
        user_policy_type=None,
        correlation_id=None,
    ):
        run = ExtractionRun(
            correlation_id=correlation_id or "extract-api-test",
            document_sha256="b" * 64,
            status="succeeded",
            started_at=datetime.now(timezone.utc).replace(tzinfo=None),
            completed_at=datetime.now(timezone.utc).replace(tzinfo=None),
            steps_json=[],
        )
        self.session.add(run)
        self.session.flush()
        return (
            {
                "document_type": "policy",
                "policy": {
                    "insured_name": "Ada Lovelace",
                    "policy_number": "API-PP-1",
                    "carrier_name": "Example Mutual",
                },
                "coverages": [{"coverage_type": "AL", "limit_amount": 1000000}],
                "raw_model": "SECRET_MODEL_TEXT",
            },
            {"source": "test"},
            None,
        )

    monkeypatch.setattr(
        "core.extraction_service.ExtractionService.process_pdf",
        _patched,
    )


def test_process_policies_api_requires_policy_write(monkeypatch, tmp_path):
    db_path = tmp_path / "api-pp-auth.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setattr(
        "core.application.context.capabilities_for_role",
        lambda role: frozenset(),
    )
    session = _session(init_db(str(db_path)), role="user", email="viewer@example.com")
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        assert client.get("/api/v1/process-policies/options").status_code == 401
        client.cookies.set("coi_session", session.raw_token)
        response = client.get("/api/v1/process-policies/options")
        assert response.status_code == 403
        assert response.json()["error_code"] == "auth.missing_capability"


def test_process_policies_api_upload_queue_job_and_save(monkeypatch, tmp_path):
    db_path = tmp_path / "api-pp-upload.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    _patch_extraction(monkeypatch)
    session = _session(init_db(str(db_path)))
    pdf = _blank_pdf()

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        options = client.get("/api/v1/process-policies/options")
        assert options.status_code == 200
        assert options.json()["data"]["extraction_enabled"] is True
        assert options.json()["data"]["max_files"] == 10

        upload = client.post(
            "/api/v1/process-policies/uploads",
            data={"requested_policy_type": "commercial_auto"},
            files={"file": ("policy.pdf", pdf, "application/pdf")},
            headers={
                "X-CSRF-Token": session.csrf_token,
                "Idempotency-Key": "batch-key-1",
            },
        )
        assert upload.status_code == 200
        payload = upload.json()["data"]
        assert payload["uploaded_count"] == 1
        assert payload["error_count"] == 0
        job_uuid = payload["job_uuids"][0]

        queue = client.get("/api/v1/process-policies/queue")
        assert queue.status_code == 200
        queue_data = queue.json()["data"]
        assert queue_data["empty"] is False
        decision_rows = queue_data["decisions"] or queue_data["inflight"] or queue_data["recent"]
        assert any(row["job_uuid"] == job_uuid for row in decision_rows)

        job = client.get(f"/api/v1/process-policies/jobs/{job_uuid}")
        assert job.status_code == 200
        job_data = job.json()["data"]
        assert job_data["filename"] == "policy.pdf"
        assert "SECRET_MODEL_TEXT" not in job.text
        assert job_data["decision"] is not None
        assert job_data["decision"]["review_href"] == (
            f"/policies/process/jobs/{job_uuid}/review"
        )
        assert job_data["decision"]["can_save_extracted"] is True

        saved = client.post(
            f"/api/v1/process-policies/jobs/{job_uuid}/save-extracted",
            json={},
            headers={
                "X-CSRF-Token": session.csrf_token,
                "Idempotency-Key": job_data["decision"]["save_idempotency_key"],
            },
        )
        assert saved.status_code == 200
        assert saved.json()["data"]["disposition"]
        assert saved.json()["data"]["job_uuid"] == job_uuid

        runs = client.get("/api/v1/process-policies/runs")
        assert runs.status_code == 200
        assert runs.json()["data"]["total_items"] >= 1


def test_process_policies_api_upload_disabled_is_not_found(monkeypatch, tmp_path):
    db_path = tmp_path / "api-pp-off.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _session(init_db(str(db_path)))
    with TestClient(
        create_app(
            _settings(extraction_jobs_inline_enabled=False),
            rate_limiter=MemoryRateLimiter(),
        )
    ) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.post(
            "/api/v1/process-policies/uploads",
            files={"file": ("policy.pdf", _blank_pdf(), "application/pdf")},
            headers={
                "X-CSRF-Token": session.csrf_token,
                "Idempotency-Key": "batch-disabled",
            },
        )
    assert response.status_code == 404
    assert response.json()["error_code"] == "resource.not_found"


def test_process_policies_manual_entry_api(monkeypatch, tmp_path):
    db_path = tmp_path / "api-pp-manual.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _session(init_db(str(db_path)))
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        options = client.get("/api/v1/process-policies/manual")
        assert options.status_code == 200
        fields = {field["name"] for field in options.json()["data"]["fields"]}
        assert "insured_name" in fields

        saved = client.post(
            "/api/v1/process-policies/manual",
            json={
                "values": {
                    "insured_name": "Grace Hopper",
                    "policy_number": "MANUAL-1",
                    "carrier_name": "Navy Mutual",
                    "effective_date": "2026-01-01",
                    "expiration_date": "2027-01-01",
                    "policy_type": "commercial_auto",
                    "classification_confidence": "high",
                }
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert saved.status_code == 200
        assert saved.json()["data"]["saved"] is True
