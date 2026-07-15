from __future__ import annotations

import hashlib
from datetime import datetime
from io import BytesIO

import pytest
from pypdf import PdfWriter

from core.application.artifact_storage import InMemoryArtifactStore
from core.application.dto.operations import ArtifactStatus, JobStatus
from core.application.extraction_jobs import (
    EXTRACTION_PROCESS_PDF_JOB_TYPE,
    ExtractionJobExecutor,
    ExtractionJobService,
    RoutedJobExecutor,
)
from core.application.job_operations import JobIdempotencyConflictError, JobOperationsService
from core.application.malware_scan import (
    AllowAllMalwareScanner,
    FailClosedMalwareScanner,
    MalwareScannerUnavailableError,
    build_malware_scanner,
)
from core.application.pdf_upload import validate_pdf_structure
from core.audit import AuditActor
from core.database import AppUser, ExtractionRun, init_db
from core.platform.unit_of_work import UnitOfWork


def _minimal_pdf() -> bytes:
    buffer = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.write(buffer)
    return buffer.getvalue()


def _actor() -> AuditActor:
    return AuditActor(user_id=1, email="op@example.com", role="user")


def test_build_malware_scanner_allow_all_outside_production():
    assert isinstance(build_malware_scanner(environment="development"), AllowAllMalwareScanner)
    assert isinstance(build_malware_scanner(environment="test"), AllowAllMalwareScanner)
    assert isinstance(build_malware_scanner(environment="production"), FailClosedMalwareScanner)


def test_create_process_pdf_job_idempotent(tmp_path):
    engine = init_db(str(tmp_path / "extract-jobs.db"))
    store = InMemoryArtifactStore()
    pdf = _minimal_pdf()
    sha = hashlib.sha256(pdf).hexdigest()
    actor = _actor()
    with UnitOfWork(engine) as uow:
        uow.session.add(AppUser(email=actor.email, role="user", status="approved"))
        uow.session.flush()
        actor = AuditActor(user_id=1, email=actor.email, role="user")
        service = ExtractionJobService(uow.session, store, actor=actor)
        first = service.create_process_pdf_job(
            content=pdf,
            filename="policy.pdf",
            content_type="application/pdf",
            sha256=sha,
            idempotency_key="upload-1",
        )
        second = service.create_process_pdf_job(
            content=pdf,
            filename="policy.pdf",
            content_type="application/pdf",
            sha256=sha,
            idempotency_key="upload-1",
        )
        uow.commit()

    assert first.created is True
    assert second.created is False
    assert first.snapshot.job_id == second.snapshot.job_id
    assert first.snapshot.job_type == EXTRACTION_PROCESS_PDF_JOB_TYPE


def test_create_process_pdf_job_idempotency_conflict(tmp_path):
    engine = init_db(str(tmp_path / "extract-jobs-conflict.db"))
    store = InMemoryArtifactStore()
    pdf = _minimal_pdf()
    sha = hashlib.sha256(pdf).hexdigest()
    with UnitOfWork(engine) as uow:
        uow.session.add(AppUser(email="op@example.com", role="user", status="approved"))
        uow.session.flush()
        actor = AuditActor(user_id=1, email="op@example.com", role="user")
        service = ExtractionJobService(uow.session, store, actor=actor)
        service.create_process_pdf_job(
            content=pdf,
            filename="policy.pdf",
            content_type="application/pdf",
            sha256=sha,
            idempotency_key="upload-1",
            force_refresh=False,
        )
        with pytest.raises(JobIdempotencyConflictError):
            service.create_process_pdf_job(
                content=pdf,
                filename="policy.pdf",
                content_type="application/pdf",
                sha256=sha,
                idempotency_key="upload-1",
                force_refresh=True,
            )


def test_executor_promotes_quarantine_and_records_run(tmp_path):
    engine = init_db(str(tmp_path / "extract-exec.db"))
    store = InMemoryArtifactStore()
    pdf = _minimal_pdf()
    sha = hashlib.sha256(pdf).hexdigest()

    def fake_process_pdf(content, api_key, **kwargs):
        session = kwargs["session"]
        correlation_id = kwargs["correlation_id"]
        run = ExtractionRun(
            correlation_id=correlation_id,
            document_sha256=sha,
            status="succeeded",
            started_at=datetime.utcnow(),
            completed_at=datetime.utcnow(),
            steps_json=[],
        )
        session.add(run)
        session.flush()
        return (
            {
                "document_type": "policy",
                "policy": {
                    "insured_name": "Ada Lovelace",
                    "policy_number": "POL-100",
                    "carrier_name": "Example Mutual",
                },
                "coverages": [{"coverage_type": "AL", "limit_amount": 1000000}],
                "vehicles": [{"year": 2020, "make": "Freightliner", "vin": "1" * 17}],
                "raw_model": "SECRET_MODEL_TEXT",
            },
            {"source": "test", "correlation_id": correlation_id},
            None,
        )

    with UnitOfWork(engine) as uow:
        uow.session.add(AppUser(email="op@example.com", role="user", status="approved"))
        uow.session.flush()
        actor = AuditActor(user_id=1, email="op@example.com", role="user")
        created = ExtractionJobService(uow.session, store, actor=actor).create_process_pdf_job(
            content=pdf,
            filename="policy.pdf",
            content_type="application/pdf",
            sha256=sha,
            idempotency_key="upload-exec",
        )
        source = JobOperationsService(uow.session).source_artifact_for_job(
            JobOperationsService(uow.session).get(str(created.snapshot.job_id))
        )
        assert source is not None
        assert source.status == ArtifactStatus.QUARANTINED.value
        uow.commit()
        job_uuid = str(created.snapshot.job_id)

    executor = ExtractionJobExecutor(
        engine,
        store,
        malware_scanner=AllowAllMalwareScanner(),
        api_key="test-key",
        process_pdf=fake_process_pdf,
    )
    assert executor.execute(job_uuid) is True

    with UnitOfWork(engine) as uow:
        job = JobOperationsService(uow.session).get(job_uuid)
        assert job is not None
        assert job.status == JobStatus.SUCCEEDED.value
        assert job.result_summary_json.get("extraction_run_id")
        assert job.result_summary_json.get("result_artifact_uuid")
        source = JobOperationsService(uow.session).source_artifact_for_job(job)
        assert source is not None
        assert source.status == ArtifactStatus.READY.value
        result = JobOperationsService(uow.session).result_artifact_for_job(job)
        assert result is not None
        assert result.kind == "extraction_result"
        assert result.status == ArtifactStatus.READY.value
        payload = store.get(result.storage_key)
        assert b"Ada Lovelace" in payload
        assert b"SECRET_MODEL_TEXT" in payload  # stored privately; not rendered by web

        service = ExtractionJobService(uow.session, store, actor=AuditActor(
            user_id=1, email="op@example.com", role="user"
        ))
        detail = service.detail(job_uuid)
        assert detail is not None
        assert detail.has_review_payload is True
        review = service.get_review_for_job(job_uuid)
        assert review is not None
        assert review.available is True
        assert review.document_type == "policy"
        assert any(field.value == "Ada Lovelace" for field in review.policy_fields)
        assert review.coverages
        assert review.vehicles


def test_get_review_without_result_artifact_is_unavailable(tmp_path):
    engine = init_db(str(tmp_path / "extract-review-miss.db"))
    store = InMemoryArtifactStore()
    pdf = _minimal_pdf()
    sha = hashlib.sha256(pdf).hexdigest()
    with UnitOfWork(engine) as uow:
        uow.session.add(AppUser(email="op@example.com", role="user", status="approved"))
        uow.session.flush()
        actor = AuditActor(user_id=1, email="op@example.com", role="user")
        created = ExtractionJobService(uow.session, store, actor=actor).create_process_pdf_job(
            content=pdf,
            filename="policy.pdf",
            content_type="application/pdf",
            sha256=sha,
            idempotency_key="upload-miss",
        )
        uow.commit()
        job_uuid = str(created.snapshot.job_id)

    with UnitOfWork(engine) as uow:
        review = ExtractionJobService(
            uow.session,
            store,
            actor=AuditActor(user_id=1, email="op@example.com", role="user"),
        ).get_review_for_job(job_uuid)
        assert review is not None
        assert review.available is False
        assert "Re-upload" in (review.unavailable_reason or "")


def test_executor_fail_closed_malware_scan(tmp_path):
    engine = init_db(str(tmp_path / "extract-malware.db"))
    store = InMemoryArtifactStore()
    pdf = _minimal_pdf()
    sha = hashlib.sha256(pdf).hexdigest()
    with UnitOfWork(engine) as uow:
        uow.session.add(AppUser(email="op@example.com", role="user", status="approved"))
        uow.session.flush()
        actor = AuditActor(user_id=1, email="op@example.com", role="user")
        created = ExtractionJobService(uow.session, store, actor=actor).create_process_pdf_job(
            content=pdf,
            filename="policy.pdf",
            content_type="application/pdf",
            sha256=sha,
            idempotency_key="upload-malware",
        )
        uow.commit()
        job_uuid = str(created.snapshot.job_id)

    executor = ExtractionJobExecutor(
        engine,
        store,
        malware_scanner=FailClosedMalwareScanner(),
        api_key="test-key",
        process_pdf=lambda *a, **k: ({}, {}, None),
    )
    assert executor.execute(job_uuid) is False
    with UnitOfWork(engine) as uow:
        job = JobOperationsService(uow.session).get(job_uuid)
        assert job.status == JobStatus.FAILED.value
        assert job.error_code == "malware_scan_unavailable"


def test_routed_executor_sends_extraction_jobs_to_extraction_executor(tmp_path):
    engine = init_db(str(tmp_path / "extract-routed.db"))
    calls: list[str] = []

    class _StubExtraction:
        def execute(self, job_uuid: str) -> bool:
            calls.append(f"extract:{job_uuid}")
            return True

    class _StubReport:
        def execute(self, job_uuid: str) -> bool:
            calls.append(f"report:{job_uuid}")
            return True

    with UnitOfWork(engine) as uow:
        uow.session.add(AppUser(email="op@example.com", role="user", status="approved"))
        uow.session.flush()
        ops = JobOperationsService(
            uow.session, actor=AuditActor(user_id=1, email="op@example.com", role="user")
        )
        job, _ = ops.create_with_outbox(
            job_type=EXTRACTION_PROCESS_PDF_JOB_TYPE,
            request_json={"document_sha256": "a" * 64},
            request_fingerprint="f" * 64,
            idempotency_key="route-1",
            audit_action="extraction.job_requested",
            audit_category="extraction",
        )
        uow.commit()
        job_uuid = job.job_uuid

    routed = RoutedJobExecutor(_StubReport(), _StubExtraction(), engine)
    assert routed.execute(job_uuid) is True
    assert calls == [f"extract:{job_uuid}"]


def test_validate_pdf_structure_rejects_non_pdf():
    with pytest.raises(Exception):
        validate_pdf_structure(b"not-a-pdf")


def test_fail_closed_scanner_raises():
    with pytest.raises(MalwareScannerUnavailableError):
        FailClosedMalwareScanner().scan(storage_key="x", content=b"%PDF", sha256="a" * 64)
