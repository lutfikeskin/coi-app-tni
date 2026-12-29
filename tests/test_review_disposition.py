"""M10 deterministic review disposition and presentation tests."""

import hashlib
from datetime import datetime, timedelta
from io import BytesIO
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter

from core.application.artifact_storage import InMemoryArtifactStore
from core.application.artifact_storage_fs import FileSystemArtifactStore
from core.application.dto.operations import ExtractionJobDetail, JobSnapshot, JobStatus
from core.application.extraction_jobs import ExtractionJobExecutor, ExtractionJobService
from core.application.extraction_review import build_extraction_review_read
from core.application.job_operations import JobOperationsService
from core.application.malware_scan import AllowAllMalwareScanner
from core.application.web_sessions import WebSessionService
from core.audit import AuditActor
from core.database import AppUser, ExtractionRun, init_db
from core.platform.unit_of_work import UnitOfWork
from policyextract.validation import (
    REVIEW_REASON_CODE_ORDER,
    ValidationFinding,
    ValidationResult,
    build_validation_metadata,
    derive_system_review_disposition,
    derive_system_review_from_payload,
    system_review_from_summary,
)
from web.app import create_app
from web.presenters.process_policies import present_process_policies_queue
from web.presenters.process_policies_decision import present_process_policies_decision
from web.security.rate_limit import MemoryRateLimiter
from web.settings import WebSettings


def _metadata(*findings: ValidationFinding) -> dict:
    return build_validation_metadata(ValidationResult(findings))


def _minimal_pdf() -> bytes:
    buffer = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.write(buffer)
    return buffer.getvalue()


def _detail(job_uuid: str, created_at: datetime) -> ExtractionJobDetail:
    snapshot = JobSnapshot(
        job_id=uuid4() if not job_uuid else UUID(job_uuid),
        job_type="extraction.process_pdf",
        status=JobStatus.SUCCEEDED,
        created_at=created_at,
        updated_at=created_at,
        result_summary={},
    )
    return ExtractionJobDetail(snapshot=snapshot, display_filename=f"{job_uuid}.pdf")


def _review(job_uuid: str, disposition: str, metadata: dict):
    return build_extraction_review_read(
        job_uuid=job_uuid,
        display_filename="policy.pdf",
        extraction_run_id=None,
        data={
            "extractable": True,
            "classification": {
                "policy_type": "commercial_auto",
                "document_type": "declarations_page",
                "confidence": "low",
            },
            "policy": {"policy_number": "SAFE-1"},
            "validation": metadata,
        },
        preview=None,
        system_review_disposition=disposition,
        system_review_priority={"PASS": 1, "REVIEW": 2, "BLOCK": 3}[disposition],
        system_reason_codes=tuple(
            derive_system_review_from_payload(
                {"extractable": True, "validation": metadata}
            ).reason_codes
        ),
    )


def test_disposition_mapping_precedence_and_confidence_independence():
    error = ValidationFinding("ERROR", "INVALID_VIN", "vehicles[0].vin", "vehicle[0]", "raw")
    warning = ValidationFinding("WARNING", "DUPLICATE_VIN", "vehicles[1].vin", "vehicle[1]", "raw")
    metadata = _metadata(warning, error)

    result = derive_system_review_disposition(True, metadata)
    assert result.disposition == "BLOCK"
    assert result.priority == 3
    assert result.reason_codes == ("INVALID_VIN", "DUPLICATE_VIN")

    for confidence in ("high", "medium", "low", None):
        payload = {
            "extractable": True,
            "classification": {"confidence": confidence},
            "validation": metadata,
        }
        assert derive_system_review_from_payload(payload) == result

    assert derive_system_review_disposition(False, metadata).reason_codes == ("NON_EXTRACTABLE",)


def test_missing_malformed_and_unknown_validation_metadata_are_safe_review_fallbacks():
    missing = derive_system_review_disposition(True, None)
    assert missing.disposition == "REVIEW"
    assert missing.reason_codes == ("VALIDATION_METADATA_UNAVAILABLE",)

    malformed = derive_system_review_disposition(True, {"summary": {"total_count": 1}})
    assert malformed.disposition == "REVIEW"
    assert malformed.reason_codes == ("VALIDATION_METADATA_MALFORMED",)
    assert derive_system_review_disposition(
        True,
        {
            "findings": None,
            "summary": {
                "total_count": 0,
                "severity_counts": {"ERROR": 0, "WARNING": 0},
                "reason_code_counts": {},
            },
        },
    ).reason_codes == ("VALIDATION_METADATA_MALFORMED",)

    unknown = derive_system_review_disposition(
        True,
        {
            "findings": [{"severity": "ERROR", "code": "SECRET_RAW_CODE"}],
            "summary": {
                "total_count": 1,
                "severity_counts": {"ERROR": 1, "WARNING": 0},
                "reason_code_counts": {"SECRET_RAW_CODE": 1},
            },
        },
    )
    assert unknown.disposition == "REVIEW"
    assert unknown.reason_codes == ("VALIDATION_METADATA_MALFORMED",)
    assert "SECRET_RAW_CODE" not in unknown.reason_codes


def test_reason_codes_are_fixed_order_deduplicated_and_bounded():
    codes = [
        code
        for code in REVIEW_REASON_CODE_ORDER
        if code
        not in {
            "NON_EXTRACTABLE",
            "VALIDATION_METADATA_UNAVAILABLE",
            "VALIDATION_METADATA_MALFORMED",
        }
    ]
    metadata = _metadata(
        *tuple(
            ValidationFinding("WARNING", code, f"field[{index}]", None, "safe")
            for index, code in enumerate(reversed(codes))
        ),
        ValidationFinding("WARNING", codes[0], "field[99]", None, "safe"),
    )
    result = derive_system_review_disposition(True, metadata)
    expected = tuple(codes[:12])
    assert result.disposition == "REVIEW"
    assert result.reason_codes == expected
    assert len(result.reason_codes) == 12


def test_review_dto_and_presenter_surface_only_safe_system_codes():
    metadata = _metadata(
        ValidationFinding(
            "WARNING", "DUPLICATE_VIN", "vehicles[1].vin", "vehicle[1]", "PRIVATE RAW MESSAGE"
        )
    )
    review = _review(str(uuid4()), "REVIEW", metadata)
    assert review.system_review_disposition == "REVIEW"
    assert review.system_reason_codes == ("DUPLICATE_VIN",)
    assert "PRIVATE RAW MESSAGE" not in str(review.system_reason_codes)
    assert "validation" not in {field.label for field in review.unknown_fields}

    detail = ExtractionJobDetail(
        snapshot=JobSnapshot(
            job_id=UUID(review.job_uuid),
            job_type="extraction.process_pdf",
            status=JobStatus.SUCCEEDED,
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow(),
        ),
        display_filename="policy.pdf",
    )
    decision = present_process_policies_decision(detail, review=review)
    assert decision.system_review_disposition == "REVIEW"
    assert decision.system_reason_codes == ("DUPLICATE_VIN",)
    assert decision.can_save_extracted is False


def test_queue_orders_dispositions_without_using_confidence():
    now = datetime.utcnow()
    specs = (
        ("00000000-0000-0000-0000-000000000001", "PASS", _metadata()),
        (
            "00000000-0000-0000-0000-000000000002",
            "REVIEW",
            _metadata(ValidationFinding("WARNING", "DUPLICATE_VIN", "x", "x", "safe")),
        ),
        (
            "00000000-0000-0000-0000-000000000003",
            "BLOCK",
            _metadata(ValidationFinding("ERROR", "INVALID_VIN", "x", "x", "safe")),
        ),
    )
    details = [
        _detail(job_uuid, now - timedelta(minutes=index))
        for index, (job_uuid, _, _) in enumerate(specs)
    ]
    reviews = {
        job_uuid: _review(job_uuid, disposition, metadata)
        for job_uuid, disposition, metadata in specs
    }
    queue = present_process_policies_queue(details, reviews=reviews)
    assert [row.system_review_disposition for row in queue.decision_rows] == [
        "BLOCK",
        "REVIEW",
        "PASS",
    ]

    low = _review(str(uuid4()), "REVIEW", specs[1][2])
    all_fields = build_extraction_review_read(
        job_uuid=low.job_uuid,
        display_filename="policy.pdf",
        extraction_run_id=None,
        data={
            "extractable": True,
            "policy": {"policy_number": "SAFE-1", "insured_name": "Safe"},
            "validation": specs[1][2],
            "field_confidences": {"policy_number": "high", "insured_name": "low"},
        },
        preview=None,
        confidence_filter="",
    )
    filtered = build_extraction_review_read(
        job_uuid=low.job_uuid,
        display_filename="policy.pdf",
        extraction_run_id=None,
        data={
            "extractable": True,
            "policy": {"policy_number": "SAFE-1", "insured_name": "Safe"},
            "validation": specs[1][2],
            "field_confidences": {"policy_number": "high", "insured_name": "low"},
        },
        preview=None,
        confidence_filter="low",
    )
    assert tuple(field.name for field in filtered.editable_policy_fields) == tuple(
        field.name for field in all_fields.editable_policy_fields
    )
    assert filtered.editable_policy_fields == all_fields.editable_policy_fields
    assert filtered.low_confidence_count == all_fields.low_confidence_count == 1
    assert filtered.medium_confidence_count == all_fields.medium_confidence_count == 0


@pytest.mark.parametrize(
    "changes",
    [
        {"review_disposition": "saved"},
        {"data": {"extractable": False}},
        {"data": {"policy_data_source": "endorsement_summary"}},
    ],
)
def test_disabled_review_has_no_collection_editors(changes):
    options = {
        "job_uuid": str(uuid4()),
        "display_filename": "policy.pdf",
        "extraction_run_id": None,
        "data": {"extractable": True},
        "preview": None,
    }
    review = build_extraction_review_read(**{**options, **changes})
    assert (
        review.vehicle_editor,
        review.driver_editor,
        review.coverage_editor,
        review.interest_editor,
    ) == (None, None, None, None)


def test_http_review_presents_safe_disposition_and_preserves_authorization(monkeypatch, tmp_path):
    db_path = tmp_path / "m10-review-http.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    store = FileSystemArtifactStore(str(tmp_path / "artifacts"))
    pdf = _minimal_pdf()
    sha = hashlib.sha256(pdf).hexdigest()
    actor = AuditActor(user_id=1, email="operator@example.com", role="user")
    with UnitOfWork(engine) as uow:
        user = AppUser(email=actor.email, role="user", status="approved")
        uow.session.add(user)
        uow.session.flush()
        actor = AuditActor(user_id=int(user.id), email=user.email, role=user.role)
        session = WebSessionService(uow.session).create(int(user.id))
        created = ExtractionJobService(uow.session, store, actor=actor).create_process_pdf_job(
            content=pdf,
            filename="policy.pdf",
            content_type="application/pdf",
            sha256=sha,
            idempotency_key="m10-http-job",
        )
        uow.commit()

    metadata = _metadata(
        ValidationFinding(
            "WARNING", "DUPLICATE_VIN", "vehicles[1].vin", "vehicle[1]", "PRIVATE RAW MESSAGE"
        )
    )

    def fake_process_pdf(content, api_key, **kwargs):
        run = ExtractionRun(
            correlation_id=kwargs["correlation_id"],
            document_sha256=sha,
            status="succeeded",
            started_at=datetime.utcnow(),
            completed_at=datetime.utcnow(),
            steps_json=[],
        )
        kwargs["session"].add(run)
        kwargs["session"].flush()
        return (
            {
                "extractable": True,
                "classification": {
                    "policy_type": "commercial_auto",
                    "document_type": "declarations_page",
                },
                "policy": {"policy_number": "HTTP-SAFE-1"},
                "validation": metadata,
                "raw_model": "PRIVATE PROVIDER RESPONSE",
            },
            {},
            None,
        )

    executor = ExtractionJobExecutor(
        engine,
        store,
        malware_scanner=AllowAllMalwareScanner(),
        api_key="test-key",
        process_pdf=fake_process_pdf,
    )
    job_uuid = str(created.snapshot.job_id)
    assert executor.execute(job_uuid) is True

    settings = WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
        artifact_dir=str(tmp_path / "artifacts"),
        gemini_api_key="test-key",
    )
    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.get(f"/policies/process/jobs/{job_uuid}/review")
        assert response.status_code == 200
        assert "Compare the extracted information with the document" in response.text
        assert "DUPLICATE_VIN" not in response.text
        assert "PRIVATE RAW MESSAGE" not in response.text
        assert "PRIVATE PROVIDER RESPONSE" not in response.text
        assert "vehicles[1].vin" not in response.text
        assert ">validation<" not in response.text
        from core.application.extraction_jobs import compute_review_state_token
        from core.application.job_operations import JobOperationsService

        with UnitOfWork(engine) as uow:
            token = compute_review_state_token(
                JobOperationsService(uow.session).get(job_uuid).result_summary_json
            )
        direct_save = client.post(
            f"/policies/process/jobs/{job_uuid}/save",
            data={
                "_csrf": session.csrf_token,
                "idempotency_key": "m10-direct-review",
                "expected_state_token": token,
                "return_to": "queue",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert direct_save.status_code == 400
        assert "requires review" in direct_save.text

        with UnitOfWork(engine) as uow:
            other = AppUser(email="other-m10@example.com", role="user", status="approved")
            uow.session.add(other)
            uow.session.flush()
            other_session = WebSessionService(uow.session).create(int(other.id))
            uow.commit()
        client.cookies.set("coi_session", other_session.raw_token)
        forbidden = client.get(f"/policies/process/jobs/{job_uuid}/review")
        assert forbidden.status_code == 404


def test_executor_persists_additive_disposition_and_owner_scope_fallback(tmp_path):
    engine = init_db(str(tmp_path / "m10-disposition.db"))
    store = InMemoryArtifactStore()
    pdf = _minimal_pdf()
    sha = hashlib.sha256(pdf).hexdigest()
    actor = AuditActor(user_id=1, email="operator@example.com", role="user")
    with UnitOfWork(engine) as uow:
        uow.session.add(AppUser(email=actor.email, role="user", status="approved"))
        uow.session.flush()
        actor = AuditActor(user_id=1, email=actor.email, role="user")
        created = ExtractionJobService(uow.session, store, actor=actor).create_process_pdf_job(
            content=pdf,
            filename="policy.pdf",
            content_type="application/pdf",
            sha256=sha,
            idempotency_key="m10-job",
        )
        uow.commit()
    job_uuid = str(created.snapshot.job_id)
    metadata = _metadata()

    def fake_process_pdf(content, api_key, **kwargs):
        run = ExtractionRun(
            correlation_id=kwargs["correlation_id"],
            document_sha256=sha,
            status="succeeded",
            started_at=datetime.utcnow(),
            completed_at=datetime.utcnow(),
            steps_json=[],
        )
        kwargs["session"].add(run)
        kwargs["session"].flush()
        return ({"extractable": True, "validation": metadata, "policy": {}}, {}, None)

    executor = ExtractionJobExecutor(
        engine,
        store,
        api_key="test-key",
        process_pdf=fake_process_pdf,
    )
    assert executor.execute(job_uuid) is True

    with UnitOfWork(engine) as uow:
        job = JobOperationsService(uow.session).get(job_uuid)
        assert job.result_summary_json["system_review_disposition"] == "PASS"
        assert job.result_summary_json["system_review_priority"] == 1
        assert job.result_summary_json["system_reason_codes"] == []
        assert system_review_from_summary(job.result_summary_json).disposition == "PASS"
        service = ExtractionJobService(uow.session, store, actor=actor)
        review = service.get_review_for_job(job_uuid, confidence_filter="low")
        assert review is not None
        assert review.system_review_disposition == "PASS"

        # A pre-M10 job summary still resolves from the private M9 artifact.
        legacy_summary = dict(job.result_summary_json)
        for key in (
            "system_review_disposition",
            "system_review_priority",
            "system_reason_codes",
        ):
            legacy_summary.pop(key, None)
        job.result_summary_json = legacy_summary
        uow.session.flush()
        legacy_review = service.get_review_for_job(job_uuid)
        assert legacy_review is not None
        assert legacy_review.system_review_disposition == "PASS"

        other = AppUser(email="other@example.com", role="user", status="approved")
        uow.session.add(other)
        uow.session.flush()
        other_actor = AuditActor(user_id=int(other.id), email=other.email, role=other.role)
        assert (
            ExtractionJobService(uow.session, store, actor=other_actor).get_review_for_job(job_uuid)
            is None
        )
