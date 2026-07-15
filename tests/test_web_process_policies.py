from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from io import BytesIO

from fastapi.testclient import TestClient
from pypdf import PdfWriter

from core.application.artifact_storage import InMemoryArtifactStore
from core.application.extraction_jobs import ExtractionJobService
from core.application.web_sessions import WebSessionService
from core.audit import AuditActor
from core.database import AppUser, ExtractionRun, init_db
from core.platform.unit_of_work import UnitOfWork
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter
from web.settings import WebSettings

FORBIDDEN_PAYLOAD_MARKERS = (
    "%PDF",
    "raw_model",
    "model_response",
    "webhook",
    "api_key",
    "GEMINI_API_KEY",
)


def _settings(**overrides) -> WebSettings:
    values = {
        "environment": "development",
        "public_origin": "http://testserver",
        "allowed_hosts": ("testserver",),
    }
    values.update(overrides)
    return WebSettings(**values)


def _session(engine, *, role: str, email: str):
    with UnitOfWork(engine) as uow:
        user = AppUser(email=email, role=role, status="approved")
        uow.session.add(user)
        uow.session.flush()
        created = WebSessionService(uow.session).create(int(user.id))
        uow.commit()
        return created


def _seed_run(engine, *, correlation_id: str = "corr-process-1") -> int:
    sha = "a" * 64
    with UnitOfWork(engine) as uow:
        run = ExtractionRun(
            correlation_id=correlation_id,
            document_sha256=sha,
            requested_policy_type="AL",
            resolved_policy_type="AL",
            document_type="policy",
            extraction_goal="extract",
            routing_source="classifier",
            source="live",
            status="succeeded",
            contract_version="test-contract",
            routing_model="routing-model",
            extraction_model="extraction-model",
            config_fingerprint="fp-test",
            started_at=datetime.now(timezone.utc).replace(tzinfo=None),
            completed_at=datetime.now(timezone.utc).replace(tzinfo=None),
            duration_ms=1500,
            input_tokens=10,
            cached_input_tokens=2,
            output_tokens=4,
            total_tokens=14,
            cost=0.0123,
            retry_count=0,
            steps_json=[{"name": "extract", "status": "ok"}],
            quality_flags_json=["low_confidence"],
        )
        uow.session.add(run)
        uow.session.flush()
        run_id = int(run.id)
        uow.commit()
        return run_id


def _blank_pdf() -> bytes:
    buffer = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.write(buffer)
    return buffer.getvalue()


def _csrf_and_idempotency(html: str) -> tuple[str, str | None]:
    csrf = re.search(r'name="_csrf" value="([^"]+)"', html)
    idem = re.search(r'name="idempotency_key" value="([^"]+)"', html)
    assert csrf
    return csrf.group(1), idem.group(1) if idem else None


def test_anonymous_process_policies_is_unauthorized(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "process-anon.db"))

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        response = client.get("/policies/process")

    assert response.status_code == 401
    assert response.json()["error_code"] == "auth.unauthorized"


def test_authenticated_without_policy_write_is_forbidden(monkeypatch, tmp_path):
    db_path = tmp_path / "process-forbidden.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setattr(
        "core.application.context.capabilities_for_role",
        lambda role: frozenset(),
    )
    session = _session(init_db(str(db_path)), role="user", email="operator@example.com")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.get("/policies/process")

    assert response.status_code == 403
    assert response.json()["error_code"] == "auth.missing_capability"


def test_operator_empty_process_policies_list(monkeypatch, tmp_path):
    db_path = tmp_path / "process-empty.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _session(init_db(str(db_path)), role="user", email="operator@example.com")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.get("/policies/process")

    assert response.status_code == 200
    assert "No extraction runs yet" in response.text
    assert "Streamlit" in response.text
    assert "Upload & Extract" not in response.text
    assert "Durable web upload is disabled" in response.text
    for marker in FORBIDDEN_PAYLOAD_MARKERS:
        assert marker not in response.text


def test_upload_when_flag_disabled_is_not_found(monkeypatch, tmp_path):
    db_path = tmp_path / "process-upload-off.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _session(init_db(str(db_path)), role="user", email="operator@example.com")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get("/policies/process")
        csrf, _ = _csrf_and_idempotency(page.text)
        response = client.post(
            "/policies/process/uploads",
            data={"_csrf": session.csrf_token, "idempotency_key": "k1"},
            files={"file": ("x.pdf", b"%PDF-1.4\n", "application/pdf")},
            headers={"X-CSRF-Token": session.csrf_token},
        )

    assert response.status_code == 404
    assert response.json()["error_code"] == "resource.not_found"


def test_upload_and_job_status_with_inline_executor(monkeypatch, tmp_path):
    db_path = tmp_path / "process-upload-on.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")

    def _patched(self, file_bytes, api_key, status_callback=None, force_refresh=False,
                 user_policy_type=None, correlation_id=None):
        run = ExtractionRun(
            correlation_id=correlation_id or "extract-test",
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
                    "policy_number": "WEB-1",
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

    settings = _settings(extraction_jobs_inline_enabled=True)
    session = _session(init_db(str(db_path)), role="user", email="operator@example.com")
    pdf = _blank_pdf()

    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get("/policies/process")
        assert "Upload and extract" in page.text
        csrf, idem = _csrf_and_idempotency(page.text)
        assert idem
        response = client.post(
            "/policies/process/uploads",
            data={"_csrf": session.csrf_token, "idempotency_key": idem},
            files={"file": ("policy.pdf", pdf, "application/pdf")},
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert response.status_code == 303
        location = response.headers["location"]
        assert location.startswith("/policies/process/jobs/")
        status = client.get(location)
        assert status.status_code == 200
        assert "Job status" in status.text
        assert "storage_key" not in status.text
        assert "GEMINI_API_KEY" not in status.text
        assert "SECRET_MODEL_TEXT" not in status.text
        assert "Open read-only review" in status.text

        review = client.get(f"{location}/review")
        assert review.status_code == 200
        assert "Read-only review" in review.text
        assert "Ada Lovelace" in review.text
        assert "Example Mutual" in review.text
        assert "SECRET_MODEL_TEXT" not in review.text
        assert "storage_key" not in review.text
        for marker in FORBIDDEN_PAYLOAD_MARKERS:
            assert marker not in review.text


def test_review_without_result_artifact_shows_reupload_guidance(monkeypatch, tmp_path):
    db_path = tmp_path / "process-review-miss.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _session(engine, role="user", email="operator@example.com")
    store = InMemoryArtifactStore()
    pdf = _blank_pdf()
    sha = hashlib.sha256(pdf).hexdigest()
    with UnitOfWork(engine) as uow:
        user = uow.session.query(AppUser).filter_by(email="operator@example.com").one()
        created = ExtractionJobService(
            uow.session,
            store,
            actor=AuditActor(user_id=int(user.id), email=user.email, role=user.role),
        ).create_process_pdf_job(
            content=pdf,
            filename="policy.pdf",
            content_type="application/pdf",
            sha256=sha,
            idempotency_key="miss-1",
        )
        uow.commit()
        job_uuid = str(created.snapshot.job_id)

    settings = _settings(extraction_jobs_inline_enabled=True)
    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.get(f"/policies/process/jobs/{job_uuid}/review")
    assert response.status_code == 200
    assert "Re-upload" in response.text
    assert "SECRET_MODEL_TEXT" not in response.text


def test_operator_seeded_run_list_and_detail(monkeypatch, tmp_path):
    db_path = tmp_path / "process-seeded.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _session(engine, role="user", email="operator@example.com")
    run_id = _seed_run(engine)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        list_response = client.get("/policies/process")
        detail_response = client.get(f"/policies/process/runs/{run_id}")
        missing = client.get("/policies/process/runs/999999")

    assert list_response.status_code == 200
    assert f"#{run_id}" in list_response.text
    assert "corr-process-1" in list_response.text
    assert "succeeded" in list_response.text
    assert "aaaaaaaaaaaa…" in list_response.text
    assert "extraction-model" in list_response.text

    assert detail_response.status_code == 200
    assert f"Run #{run_id}" in detail_response.text
    assert "corr-process-1" in detail_response.text
    assert "succeeded" in detail_response.text
    assert "test-contract" in detail_response.text
    assert "$0.0123" in detail_response.text
    assert "Back to run history" in detail_response.text
    assert "intentionally omitted" in detail_response.text

    assert missing.status_code == 404

    for body in (list_response.text, detail_response.text):
        for marker in FORBIDDEN_PAYLOAD_MARKERS:
            assert marker not in body
        assert "%PDF" not in body
        assert "low_confidence" not in body
        assert '"name": "extract"' not in body


def test_htmx_fragments_for_list_and_detail(monkeypatch, tmp_path):
    db_path = tmp_path / "process-htmx.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _session(engine, role="admin", email="admin@example.com")
    run_id = _seed_run(engine, correlation_id="corr-htmx-1")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        list_frag = client.get(
            "/policies/process",
            headers={"HX-Request": "true"},
        )
        detail_frag = client.get(
            f"/policies/process/runs/{run_id}",
            headers={"HX-Request": "true"},
        )

    assert list_frag.status_code == 200
    assert 'id="process-policies-runs"' in list_frag.text
    assert "Authenticated workspace" not in list_frag.text
    assert "corr-htmx-1" in list_frag.text

    assert detail_frag.status_code == 200
    assert 'id="process-policies-run-detail"' in detail_frag.text
    assert "Authenticated workspace" not in detail_frag.text
