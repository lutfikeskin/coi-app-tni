"""Scanned pages stay out of the AI provider unless an admin approves OCR."""

from __future__ import annotations

import hashlib
import re

import pytest
from fastapi.testclient import TestClient

from core.application.artifact_storage import InMemoryArtifactStore
from core.application.dto.operations import JobStatus
from core.application.errors import ForbiddenError, OperationNotRetryableError
from core.application.extraction_jobs import ExtractionJobExecutor, ExtractionJobService
from core.application.job_operations import JobOperationsService
from core.application.malware_scan import AllowAllMalwareScanner
from core.audit import AuditActor
from core.database import AppUser, AuditEvent, init_db
from core.platform.unit_of_work import UnitOfWork
from modules.extraction import identifier_protection as ip
from tests.test_web_process_policies import _blank_pdf, _session, _settings
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter


def _blocked_payload() -> dict:
    return {
        "document_type": "unknown",
        "extractable": False,
        "message": "Scanned document.",
        "classification": {"document_type": "unknown", "policy_type": "unknown"},
        "identifier_protection": {
            "status": ip.STATUS_BLOCKED,
            "reason_code": ip.REASON_NO_TEXT_LAYER,
            "scanned_policy": ip.SCANNED_WITHHOLD,
            "withheld_reasons": {ip.WITHHELD_REASON_NO_TEXT_LAYER: 2},
            "pages_withheld": [1, 2],
            "images_blanked": 0,
            "notes": ["2 of 2 pages are scanned images."],
        },
    }


@pytest.fixture
def ocr_installed(monkeypatch):
    monkeypatch.setattr(ip, "ocr_available", lambda: True)


def _users(engine) -> tuple[AuditActor, AuditActor]:
    with UnitOfWork(engine) as uow:
        operator = AppUser(email="operator@example.com", role="operator", status="approved")
        admin = AppUser(email="admin@example.com", role="admin", status="approved")
        uow.session.add_all([operator, admin])
        uow.session.flush()
        actors = (
            AuditActor(user_id=int(operator.id), email=operator.email, role="operator"),
            AuditActor(user_id=int(admin.id), email=admin.email, role="admin"),
        )
        uow.commit()
    return actors


def _blocked_job(engine, store, operator: AuditActor, calls: list[dict]) -> str:
    pdf = _blank_pdf()
    with UnitOfWork(engine) as uow:
        created = ExtractionJobService(uow.session, store, actor=operator).create_process_pdf_job(
            content=pdf,
            filename="scan.pdf",
            content_type="application/pdf",
            sha256=hashlib.sha256(pdf).hexdigest(),
            idempotency_key="upload-1",
        )
        uow.commit()
        job_uuid = str(created.snapshot.job_id)
    _executor(engine, store, calls).execute(job_uuid)
    return job_uuid


def _executor(engine, store, calls: list[dict]) -> ExtractionJobExecutor:
    def fake_process_pdf(content, api_key, **kwargs):
        calls.append(kwargs)
        return _blocked_payload(), {"source": "api"}, None

    return ExtractionJobExecutor(
        engine,
        store,
        malware_scanner=AllowAllMalwareScanner(),
        api_key="test-key",
        process_pdf=fake_process_pdf,
    )


# --------------------------------------------------------------------------- #
# Policy
# --------------------------------------------------------------------------- #


def test_scanned_pages_are_withheld_unless_ocr_is_configured():
    assert ip.scanned_policy({}) == ip.SCANNED_WITHHOLD
    assert ip.scanned_policy({"IDENTIFIER_PROTECTION_SCANNED": "anything"}) == ip.SCANNED_WITHHOLD
    assert ip.scanned_policy({"IDENTIFIER_PROTECTION_SCANNED": "OCR"}) == ip.SCANNED_OCR
    assert ip.normalize_scanned_policy(" ocr ") == ip.SCANNED_OCR
    assert ip.normalize_scanned_policy("bogus") is None
    assert ip.normalize_scanned_policy(None) is None


def test_ocr_approval_is_offered_only_for_recoverable_withholding(ocr_installed, monkeypatch):
    blocked = _blocked_payload()["identifier_protection"]
    assert ip.ocr_approval_available(blocked)
    mixed = {
        "status": ip.STATUS_PROTECTED,
        "scanned_policy": ip.SCANNED_WITHHOLD,
        "withheld_reasons": {ip.WITHHELD_REASON_NO_TEXT_LAYER: 1},
    }
    assert ip.ocr_approval_available(mixed)
    images_only = {**mixed, "withheld_reasons": {}, "images_blanked": 2}
    assert ip.ocr_approval_available(images_only)

    assert not ip.ocr_approval_available({**blocked, "scanned_policy": ip.SCANNED_OCR})
    assert not ip.ocr_approval_available({**blocked, "reason_code": ip.REASON_UNREADABLE})
    assert not ip.ocr_approval_available({**blocked, "reason_code": ip.REASON_VERIFY_FAILED})
    unverified = {**mixed, "withheld_reasons": {ip.WITHHELD_REASON_UNVERIFIED: 1}}
    assert not ip.ocr_approval_available(unverified)
    assert not ip.ocr_approval_available(None)
    monkeypatch.setattr(ip, "ocr_available", lambda: False)
    assert not ip.ocr_approval_available(blocked)


def test_blocked_scan_tells_the_operator_to_upload_the_digital_copy_or_ask_an_admin(
    ocr_installed,
):
    import pymupdf

    with pymupdf.open() as doc:
        page = doc.new_page()
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), False)
        pix.clear_with(200)
        page.insert_image(page.rect, pixmap=pix)
        source = doc.tobytes()
    result = ip.protect_document(source, mode=ip.MODE_ENFORCE, scanned=ip.SCANNED_WITHHOLD)
    assert result.blocked
    assert "ask an admin to approve OCR" in result.message
    assert ip.ocr_approval_available(result.summary())


# --------------------------------------------------------------------------- #
# Service
# --------------------------------------------------------------------------- #


def test_admin_approval_reruns_with_ocr_for_the_uploader(tmp_path, ocr_installed):
    engine = init_db(str(tmp_path / "approve.db"))
    store = InMemoryArtifactStore()
    operator, admin = _users(engine)
    calls: list[dict] = []
    job_uuid = _blocked_job(engine, store, operator, calls)
    assert "scanned_policy" not in calls[0]

    with UnitOfWork(engine) as uow:
        detail = ExtractionJobService(uow.session, store, actor=operator).detail(job_uuid)
        assert detail.snapshot.status == JobStatus.SUCCEEDED
        assert detail.ocr_approval_available is True

    with UnitOfWork(engine) as uow:
        service = ExtractionJobService(uow.session, store, actor=admin)
        first = service.approve_ocr_for_job(job_uuid, idempotency_key="approve-1")
        replay = service.approve_ocr_for_job(job_uuid, idempotency_key="approve-1")
        uow.commit()
    assert first.created is True and replay.created is False
    assert first.snapshot.job_id == replay.snapshot.job_id
    new_job_uuid = str(first.snapshot.job_id)

    with UnitOfWork(engine) as uow:
        ops = JobOperationsService(uow.session)
        new_job = ops.get(new_job_uuid)
        original = ops.get(job_uuid)
        assert new_job.actor_user_id == operator.user_id
        assert new_job.request_json["scanned_policy"] == ip.SCANNED_OCR
        assert new_job.request_json["ocr_approved_from"] == job_uuid
        assert new_job.request_json["ocr_approved_by_user_id"] == admin.user_id
        assert original.result_summary_json["ocr_approved_job_uuid"] == new_job_uuid
        new_source = ops.source_artifact_for_job(new_job)
        old_source = ops.source_artifact_for_job(original)
        assert store.get(new_source.storage_key) == store.get(old_source.storage_key)
        audit = uow.session.query(AuditEvent).filter_by(action="extraction.ocr_approved").one()
        assert audit.object_id == new_job_uuid
        assert audit.actor_user_id == admin.user_id
        operator_view = ExtractionJobService(uow.session, store, actor=operator)
        assert operator_view.detail(new_job_uuid) is not None
        assert operator_view.detail(job_uuid).ocr_approval_available is False
        assert operator_view.detail(job_uuid).ocr_approved_job_uuid == new_job_uuid

    with (
        UnitOfWork(engine) as uow,
        pytest.raises(OperationNotRetryableError, match="already approved"),
    ):
        ExtractionJobService(uow.session, store, actor=admin).approve_ocr_for_job(
            job_uuid, idempotency_key="approve-2"
        )

    _executor(engine, store, calls).execute(new_job_uuid)
    assert calls[-1]["scanned_policy"] == ip.SCANNED_OCR


def test_operators_cannot_approve_ocr(tmp_path, ocr_installed):
    engine = init_db(str(tmp_path / "forbidden.db"))
    store = InMemoryArtifactStore()
    operator, _admin = _users(engine)
    job_uuid = _blocked_job(engine, store, operator, [])
    with UnitOfWork(engine) as uow, pytest.raises(ForbiddenError):
        ExtractionJobService(uow.session, store, actor=operator).approve_ocr_for_job(
            job_uuid, idempotency_key="approve-1"
        )


def test_approval_is_refused_when_nothing_was_withheld(tmp_path, monkeypatch):
    monkeypatch.setattr(ip, "ocr_available", lambda: False)
    engine = init_db(str(tmp_path / "not-approvable.db"))
    store = InMemoryArtifactStore()
    operator, admin = _users(engine)
    job_uuid = _blocked_job(engine, store, operator, [])
    with UnitOfWork(engine) as uow, pytest.raises(OperationNotRetryableError):
        ExtractionJobService(uow.session, store, actor=admin).approve_ocr_for_job(
            job_uuid, idempotency_key="approve-1"
        )


# --------------------------------------------------------------------------- #
# Web
# --------------------------------------------------------------------------- #


def _web_blocked_job(client, email: str) -> str:
    runtime = client.app.state.runtime
    with UnitOfWork(runtime.engine) as uow:
        user = uow.session.query(AppUser).filter_by(email=email).one()
        operator = AuditActor(user_id=int(user.id), email=user.email, role=user.role)
    return _blocked_job(runtime.engine, runtime.artifact_store(), operator, [])


def test_operator_sees_the_message_but_no_approval_button(tmp_path, monkeypatch, ocr_installed):
    db_path = tmp_path / "web-operator.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _session(init_db(str(db_path)), role="operator", email="operator@example.com")
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        job_uuid = _web_blocked_job(client, "operator@example.com")
        page = client.get(f"/policies/process/jobs/{job_uuid}", follow_redirects=True)
        assert page.status_code == 200
        assert "ask an admin to approve OCR" in page.text
        assert "Approve OCR and re-run" not in page.text
        denied = client.post(
            f"/policies/process/jobs/{job_uuid}/approve-ocr",
            data={"_csrf": session.csrf_token, "idempotency_key": "x"},
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert denied.status_code == 403


def test_admin_approves_ocr_from_the_job_page(tmp_path, monkeypatch, ocr_installed):
    db_path = tmp_path / "web-admin.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    _session(engine, role="operator", email="operator@example.com")
    admin = _session(engine, role="admin", email="admin@example.com")
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", admin.raw_token)
        # The approved re-run must not reach a real provider from a test.
        dispatched: list[str] = []
        monkeypatch.setattr(client.app.state.runtime, "dispatch_job", dispatched.append)
        job_uuid = _web_blocked_job(client, "operator@example.com")
        page = client.get(f"/policies/process/jobs/{job_uuid}", follow_redirects=True)
        assert "Approve OCR and re-run" in page.text
        key = re.search(
            r'approve-ocr".*?name="idempotency_key" value="([^"]+)"', page.text, re.DOTALL
        ).group(1)
        approved = client.post(
            f"/policies/process/jobs/{job_uuid}/approve-ocr",
            data={"_csrf": admin.csrf_token, "idempotency_key": key},
            headers={"X-CSRF-Token": admin.csrf_token, "HX-Request": "true"},
            follow_redirects=False,
        )
        assert approved.status_code == 204
        new_location = approved.headers["HX-Redirect"]
        assert new_location != f"/policies/process/jobs/{job_uuid}"

        again = client.post(
            f"/policies/process/jobs/{job_uuid}/approve-ocr",
            data={"_csrf": admin.csrf_token, "idempotency_key": "another-key"},
            headers={"X-CSRF-Token": admin.csrf_token, "HX-Request": "true"},
            follow_redirects=False,
        )
        assert again.status_code == 409
        assert 'id="process-policies-ocr-approval"' in again.text
        assert "already approved" in again.text

        original = client.get(f"/policies/process/jobs/{job_uuid}", follow_redirects=True)
        assert "OCR approved." in original.text
        assert new_location in original.text
