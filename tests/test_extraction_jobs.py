from __future__ import annotations

import hashlib
import socket
import struct
import threading
import time
from datetime import datetime
from io import BytesIO

import pytest
from pypdf import PdfWriter
from sqlalchemy.exc import IntegrityError

from core.application.artifact_storage import ArtifactNotFoundError, InMemoryArtifactStore
from core.application.dto.extraction_review import ReviewCollectionOverrides
from core.application.dto.operations import ArtifactStatus, JobStatus
from core.application.errors import (
    ApplicationValidationError,
    IdempotencyConflictError,
    OperationNotRetryableError,
    ResourceNotFoundError,
    StaleVersionError,
    UnsupportedMediaError,
)
from core.application.evaluation_corpus import validate_corpus_intake
from core.application.extraction_jobs import (
    EXTRACTION_PROCESS_PDF_JOB_TYPE,
    ExtractionJobExecutor,
    ExtractionJobService,
    JobReviewSaveCommand,
    RoutedJobExecutor,
)
from core.application.identity_service import ReviewIdentityDecision
from core.application.job_operations import JobIdempotencyConflictError, JobOperationsService
from core.application.malware_scan import (
    AllowAllMalwareScanner,
    FailClosedMalwareScanner,
    MalwareScannerUnavailableError,
    MalwareScanResult,
    build_malware_scanner,
)
from core.application.pdf_upload import validate_pdf_structure
from core.application.policy_review import PolicyReviewService, ReviewSaveCommand
from core.audit import AuditActor
from core.database import (
    AdditionalInterest,
    ApiUsage,
    AppEvent,
    AppUser,
    Artifact,
    AuditEvent,
    Customer,
    Document,
    ExtractedField,
    ExtractionRun,
    Job,
    Policy,
    PolicyHistory,
    PolicyRelationship,
    PolicyRevision,
    init_db,
)
from core.extraction_service import ExtractionService
from core.logger import logger
from core.platform.unit_of_work import UnitOfWork


def _minimal_pdf() -> bytes:
    buffer = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.write(buffer)
    return buffer.getvalue()


def _actor() -> AuditActor:
    return AuditActor(user_id=1, email="op@example.com", role="user")


def _review_service(session, store) -> ExtractionJobService:
    return ExtractionJobService(session, store, actor=_actor())


def _save_review_for_job(session, store, job_uuid: str, **kwargs):
    identity_keys = ("confirm_customer_id", "deny_customer_match", "create_customer_name")
    identity_kwargs = {key: kwargs.pop(key) for key in identity_keys if key in kwargs}
    if identity_kwargs:
        kwargs["review_identity"] = ReviewIdentityDecision(**identity_kwargs)
    return _review_service(session, store).save_review(
        JobReviewSaveCommand(job_uuid=job_uuid, **kwargs)
    )


def test_review_validation_highlights_source_vehicle_and_accepts_bundled_gl(tmp_path):
    engine = init_db(str(tmp_path / "row-errors.db"))
    store = InMemoryArtifactStore()
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="row-errors")
    payload = _saveable_payload()
    payload["document_type"] = "certificate_of_insurance"
    payload["classification"]["document_type"] = "certificate_of_insurance"
    payload["vehicles"] = [{"vin": "ZZZINVALID"}, {"vin": "1HGCM82633A004352"}]
    payload["coverages"] = [
        {"coverage_code": "GL_OCCURRENCE", "limits": {"per_occurrence": 1000000}}
    ]
    _execute_with_payload(engine, store, job_uuid, payload)
    with UnitOfWork(engine) as uow:
        review = _review_service(uow.session, store).get_review_for_job(job_uuid)
        assert "17 letters and numbers" in review.vehicle_editor.rows[0].errors["vin"]
        assert not review.vehicle_editor.rows[1].errors
        assert "DISALLOWED_COVERAGE_CODE" not in review.system_reason_codes
        assert review.coverage_editor.enabled
        assert not review.coverage_editor.rows[0].errors
        from fastapi.templating import Jinja2Templates

        from web.presenters.process_policies import present_process_policies_review

        html = (
            Jinja2Templates(directory="web/templates")
            .get_template("fragments/process_policies_review.html")
            .render(review=present_process_policies_review(review), csrf_token="test")
        )
        assert 'href="#vehicle-0-vin"' in html
        assert 'id="vehicle-error-0-vin"' in html
        assert 'id="vehicle-error-1-vin"' not in html
        assert "confirm_existing_update" not in html
        assert "does not override errors" not in html
        with pytest.raises(ApplicationValidationError):
            _save_review_for_job(
                uow.session,
                store,
                job_uuid,
                idempotency_key="invalid-save",
                confirm_existing_update=True,
            )
        assert uow.session.query(Policy).count() == 0
        corrected = _review_service(uow.session, store).build_review_with_submitted_values(
            job_uuid,
            collection_overrides=ReviewCollectionOverrides(
                vehicles=[{"vin": "1HGCM82633A004352"}],
                vehicle_drafts=[{"vin": "1HGCM82633A004352"}],
            ),
        )
        assert "INVALID_VIN" not in corrected.system_reason_codes
        assert not corrected.vehicle_editor.rows[0].errors


@pytest.mark.parametrize("amount", [2000000, None])
def test_review_preserves_structured_coverage_edit_or_deletion(tmp_path, amount):
    engine = init_db(str(tmp_path / "coverage-edits.db"))
    store = InMemoryArtifactStore()
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="coverage-create")
    payload = _saveable_payload()
    payload["policy"]["liability_limit"] = "$1,000,000"
    payload["coverages"] = [
        {"coverage_code": "AUTO_LIAB_CSL", "limits": {"combined_single_limit": 1000000}}
    ]
    _execute_with_payload(engine, store, job_uuid, payload)
    rows = (
        []
        if amount is None
        else [{"coverage_code": "AUTO_LIAB_CSL", "limits": {"combined_single_limit": amount}}]
    )
    with UnitOfWork(engine) as uow:
        if amount is not None:
            with pytest.raises(ApplicationValidationError, match="not editable"):
                _save_review_for_job(
                    uow.session,
                    store,
                    job_uuid,
                    idempotency_key="coverage-conflict",
                    policy_overrides={"liability_limit": "$3,000,000"},
                    collection_overrides=ReviewCollectionOverrides(coverages=rows),
                )
            assert uow.session.query(Policy).count() == 0
        result = _save_review_for_job(
            uow.session,
            store,
            job_uuid,
            idempotency_key="coverage-save",
            collection_overrides=ReviewCollectionOverrides(coverages=rows),
        )
        assert result.success
        uow.commit()
    with UnitOfWork(engine) as uow:
        policy = uow.session.query(Policy).one()
        assert [c.combined_single_limit for c in policy.coverages] == (
            [] if amount is None else [amount]
        )


def test_omitted_address_is_previewed_and_requires_confirmation(tmp_path):
    engine = init_db(str(tmp_path / "replacement-confirm.db"))
    store = InMemoryArtifactStore()
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="address-create")
    payload = _saveable_payload()
    with UnitOfWork(engine) as uow:
        initial = {**payload, "policy": {**payload["policy"], "insured_address": "123 Test Street"}}
        assert (
            PolicyReviewService(uow.session, actor=_actor())
            .save_reviewed(initial, commit=False)
            .success
        )
        uow.commit()
    _execute_with_payload(engine, store, job_uuid, payload)
    with UnitOfWork(engine) as uow:
        preview = PolicyReviewService(uow.session, actor=_actor()).preview(payload)
        assert preview.diff_preview["is_changed"]
        assert "insured_address" in {change["field"] for change in preview.diff_preview["changes"]}
        with pytest.raises(ApplicationValidationError, match="confirm"):
            _save_review_for_job(
                uow.session, store, job_uuid, idempotency_key="address-unconfirmed"
            )
        assert uow.session.query(Policy).one().insured_address == "123 Test Street"
        assert _save_review_for_job(
            uow.session,
            store,
            job_uuid,
            idempotency_key="address-confirmed",
            reviewed_diff_token=_review_service(uow.session, store)
            .get_review_for_job(job_uuid)
            .reviewed_diff_token,
            confirm_existing_update=True,
        ).success
        uow.commit()
    with UnitOfWork(engine) as uow:
        assert uow.session.query(Policy).one().insured_address is None
        preview = PolicyReviewService(uow.session, actor=_actor()).preview(payload)
        assert not preview.diff_preview["is_changed"]


def test_multi_policy_document_is_blocked_without_writes(tmp_path):
    engine = init_db(str(tmp_path / "coi-selection.db"))
    store = InMemoryArtifactStore()
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="coi-create")
    payload = {
        "classification": {"policy_type": "unknown", "document_type": "certificate_of_insurance"},
        "policy_data_source": "coi_summary",
        "policy": {"policy_number": "AUTO-1", "general_liability_limit": "$9,000,000"},
        "coi_summary": {
            "insured": {"name": "Test Fleet"},
            "policies": [
                {
                    "policy_number": "AUTO-1",
                    "carrier_name": "Auto Carrier",
                    "policy_type": "commercial_auto",
                    "limits": {"liability_limit": "$1,000,000"},
                },
                {
                    "policy_number": "GL-1",
                    "carrier_name": "GL Carrier",
                    "policy_type": "general_liability",
                    "limits": {"gl_occurrence_limit": "$9,000,000"},
                },
            ],
        },
        "coverages": [{"coverage_code": "GL_OCCURRENCE", "limits": {"per_occurrence": 9000000}}],
    }
    _execute_with_payload(engine, store, job_uuid, payload)
    with UnitOfWork(engine) as uow:
        service = _review_service(uow.session, store)
        read = service.get_review_for_job(job_uuid)
        assert not read.available and not read.can_save
        assert "multiple policies" in read.unavailable_reason
        with pytest.raises(ApplicationValidationError, match="multiple policies"):
            _save_review_for_job(uow.session, store, job_uuid, idempotency_key="coi-blocked")
        assert uow.session.query(Policy).count() == 0


def test_extraction_job_service_owns_review_save():
    assert hasattr(ExtractionJobService, "save_review")
    assert hasattr(PolicyReviewService, "save")


def test_review_save_command_job_compatibility_delegates_to_job_owner(tmp_path):
    engine = init_db(str(tmp_path / "review-command-compat.db"))
    store = InMemoryArtifactStore()
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="compat-create")
    _execute_with_payload(
        engine,
        store,
        job_uuid,
        _saveable_payload(policy_number="POL-COMPAT-1"),
    )

    with UnitOfWork(engine) as uow:
        result = PolicyReviewService(
            uow.session,
            actor=_actor(),
            artifact_store=store,
        ).save(
            ReviewSaveCommand(
                job_uuid=job_uuid,
                idempotency_key="compat-save",
            )
        )
        uow.commit()

    assert result.success is True
    assert result.disposition == "saved"


def _saveable_payload(
    *,
    policy_number: str = "POL-SAVE-1",
    extractable: bool | None = None,
) -> dict:
    payload: dict = {
        "document_type": "policy",
        "classification": {"policy_type": "commercial_auto", "document_type": "policy_declaration"},
        "policy": {
            "insured_name": "Ada Lovelace",
            "policy_number": policy_number,
            "carrier_name": "Example Mutual",
            "effective_date": "2026-01-01",
            "expiration_date": "2027-01-01",
        },
        "coverages": [{"coverage_type": "AL", "limit_amount": 1000000}],
        "vehicles": [],
        "drivers": [],
    }
    if extractable is not None:
        payload["extractable"] = extractable
    return payload


def _seed_user_and_job(engine, store, *, idempotency_key: str):
    pdf = _minimal_pdf()
    sha = hashlib.sha256(pdf).hexdigest()
    with UnitOfWork(engine) as uow:
        user = uow.session.query(AppUser).filter_by(email="op@example.com").one_or_none()
        if user is None:
            user = AppUser(email="op@example.com", role="user", status="approved")
            uow.session.add(user)
            uow.session.flush()
        actor = AuditActor(user_id=int(user.id), email=user.email, role=user.role)
        created = ExtractionJobService(uow.session, store, actor=actor).create_process_pdf_job(
            content=pdf,
            filename="policy.pdf",
            content_type="application/pdf",
            sha256=sha,
            idempotency_key=idempotency_key,
        )
        uow.commit()
        return str(created.snapshot.job_id), sha


def _execute_with_payload(engine, store, job_uuid: str, payload: dict) -> None:
    sha = hashlib.sha256(_minimal_pdf()).hexdigest()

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
        session.commit()
        data = dict(payload)
        data["_extraction_run_id"] = int(run.id)
        data["_source_document_sha256"] = sha
        return (data, {"source": "test", "correlation_id": correlation_id}, None)

    executor = ExtractionJobExecutor(
        engine,
        store,
        malware_scanner=AllowAllMalwareScanner(),
        api_key="test-key",
        process_pdf=fake_process_pdf,
    )
    assert executor.execute(job_uuid) is True


def test_build_malware_scanner_fails_closed_in_production_unless_explicitly_accepted():
    from core.application.malware_scan import ClamdMalwareScanner

    assert isinstance(
        build_malware_scanner(environment="development", env={}), AllowAllMalwareScanner
    )
    assert isinstance(build_malware_scanner(environment="test", env={}), AllowAllMalwareScanner)
    assert isinstance(
        build_malware_scanner(environment="production", env={}), FailClosedMalwareScanner
    )
    assert isinstance(
        build_malware_scanner(environment="production", env={"MALWARE_SCAN_ACCEPT_ALLOW_ALL": "1"}),
        AllowAllMalwareScanner,
    )
    assert isinstance(
        build_malware_scanner(
            environment="production", env={"MALWARE_SCAN_ACCEPT_ALLOW_ALL": "true"}
        ),
        FailClosedMalwareScanner,
    )
    scanner = build_malware_scanner(
        environment="development",
        env={
            "MALWARE_SCANNER_URL": "tcp://clamd.internal:3311",
            "MALWARE_SCANNER_TIMEOUT_SECONDS": "5",
        },
    )
    assert isinstance(scanner, ClamdMalwareScanner)
    assert (scanner.host, scanner.port, scanner.timeout_seconds) == ("clamd.internal", 3311, 5.0)
    default_port = build_malware_scanner(
        environment="production", env={"MALWARE_SCANNER_URL": "tcp://clamd.internal"}
    )
    assert isinstance(default_port, ClamdMalwareScanner) and default_port.port == 3310


@pytest.mark.parametrize(
    "env,setting",
    [
        ({"MALWARE_SCANNER_URL": "http://clamd.internal:3310"}, "MALWARE_SCANNER_URL"),
        ({"MALWARE_SCANNER_URL": "tcp://clamd.internal:notaport"}, "MALWARE_SCANNER_URL"),
        ({"MALWARE_SCANNER_URL": "tcp://user:secret@clamd.internal:3310"}, "MALWARE_SCANNER_URL"),
        ({"MALWARE_SCANNER_URL": "tcp://clamd.internal:3310/path"}, "MALWARE_SCANNER_URL"),
        (
            {
                "MALWARE_SCANNER_URL": "tcp://clamd.internal:3310",
                "MALWARE_SCANNER_TIMEOUT_SECONDS": "0",
            },
            "MALWARE_SCANNER_TIMEOUT_SECONDS",
        ),
        (
            {
                "MALWARE_SCANNER_URL": "tcp://clamd.internal:3310",
                "MALWARE_SCANNER_TIMEOUT_SECONDS": "soon",
            },
            "MALWARE_SCANNER_TIMEOUT_SECONDS",
        ),
    ],
)
def test_malware_scanner_settings_errors_name_the_setting_only(env, setting):
    from core.application.malware_scan import validate_malware_scanner_settings

    with pytest.raises(ValueError, match=setting) as caught:
        validate_malware_scanner_settings(env)
    assert "secret" not in str(caught.value)
    assert "clamd.internal" not in str(caught.value)
    with pytest.raises(ValueError, match=setting):
        build_malware_scanner(environment="production", env=env)


class _FakeClamd:
    """Minimal clamd INSTREAM endpoint on 127.0.0.1 for adapter tests."""

    def __init__(self, reply: bytes | None, *, hang_seconds: float = 0.0) -> None:
        self.reply = reply
        self.hang_seconds = hang_seconds
        self.commands: list[bytes] = []
        self.received: list[bytes] = []
        self._server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server.bind(("127.0.0.1", 0))
        self._server.listen(1)
        self.port = int(self._server.getsockname()[1])
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        try:
            conn, _ = self._server.accept()
        except OSError:
            return
        with conn:
            conn.settimeout(5)
            data = b""
            while b"\0" not in data:
                more = conn.recv(1024)
                if not more:
                    return
                data += more
            command, _, data = data.partition(b"\0")
            self.commands.append(command)
            payload = bytearray()
            while True:
                while len(data) < 4:
                    data += conn.recv(65536)
                (length,) = struct.unpack("!I", data[:4])
                data = data[4:]
                if length == 0:
                    break
                while len(data) < length:
                    data += conn.recv(65536)
                payload.extend(data[:length])
                data = data[length:]
            self.received.append(bytes(payload))
            if self.hang_seconds:
                time.sleep(self.hang_seconds)
                return
            if self.reply is not None:
                conn.sendall(self.reply)

    def close(self) -> None:
        self._server.close()
        self._thread.join(timeout=5)


@pytest.mark.parametrize(
    "reply,clean,detail",
    [
        (b"stream: OK\0", True, "clean"),
        (b"stream: Eicar-Test-Signature FOUND\0", False, "Eicar-Test-Signature"),
    ],
)
def test_clamd_scanner_streams_content_and_reads_the_verdict(reply, clean, detail):
    from core.application.malware_scan import ClamdMalwareScanner

    content = b"%PDF-1.4 " + bytes(range(256)) * 700  # spans more than one 64 KiB chunk
    server = _FakeClamd(reply)
    try:
        scanner = ClamdMalwareScanner("127.0.0.1", server.port, timeout_seconds=5)
        result = scanner.scan(storage_key="quarantine/upload.pdf", content=content, sha256="a" * 64)
    finally:
        server.close()
    assert result == MalwareScanResult(clean=clean, scanner_name="clamd", detail=detail)
    assert server.commands == [b"zINSTREAM"]
    assert server.received == [content]


@pytest.mark.parametrize(
    "reply", [b"INSTREAM size limit exceeded. ERROR\0", b"", b"stream: something else\0"]
)
def test_clamd_scanner_fails_closed_on_unexpected_replies(reply):
    from core.application.malware_scan import ClamdMalwareScanner

    server = _FakeClamd(reply)
    try:
        scanner = ClamdMalwareScanner("127.0.0.1", server.port, timeout_seconds=5)
        with pytest.raises(MalwareScannerUnavailableError) as caught:
            scanner.scan(storage_key="quarantine/upload.pdf", content=b"%PDF-1.4", sha256="a" * 64)
    finally:
        server.close()
    assert "quarantine" not in str(caught.value)


def test_clamd_scanner_fails_closed_when_unreachable_or_slow():
    from core.application.malware_scan import ClamdMalwareScanner

    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    closed_port = int(probe.getsockname()[1])
    probe.close()
    with pytest.raises(MalwareScannerUnavailableError):
        ClamdMalwareScanner("127.0.0.1", closed_port, timeout_seconds=1).scan(
            storage_key="quarantine/upload.pdf", content=b"%PDF-1.4", sha256="a" * 64
        )

    server = _FakeClamd(None, hang_seconds=1.5)
    try:
        with pytest.raises(MalwareScannerUnavailableError):
            ClamdMalwareScanner("127.0.0.1", server.port, timeout_seconds=0.3).scan(
                storage_key="quarantine/upload.pdf", content=b"%PDF-1.4", sha256="a" * 64
            )
    finally:
        server.close()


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


def test_create_process_pdf_job_rejects_unsupported_policy_type(tmp_path):
    engine = init_db(str(tmp_path / "extract-jobs-policy-type.db"))
    store = InMemoryArtifactStore()
    pdf = _minimal_pdf()
    sha = hashlib.sha256(pdf).hexdigest()
    with UnitOfWork(engine) as uow:
        uow.session.add(AppUser(email="op@example.com", role="user", status="approved"))
        uow.session.flush()
        actor = AuditActor(user_id=1, email="op@example.com", role="user")
        with pytest.raises(ApplicationValidationError) as exc_info:
            ExtractionJobService(uow.session, store, actor=actor).create_process_pdf_job(
                content=pdf,
                filename="policy.pdf",
                content_type="application/pdf",
                sha256=sha,
                idempotency_key="upload-policy-type",
                requested_policy_type="arbitrary_policy_semantics",
            )

    assert exc_info.value.field_errors[0].field == "requested_policy_type"
    assert "supported policy type" in exc_info.value.detail


def test_create_process_pdf_job_rejects_quote_document_type(tmp_path):
    engine = init_db(str(tmp_path / "extract-jobs-doc-type.db"))
    store = InMemoryArtifactStore()
    pdf = _minimal_pdf()
    sha = hashlib.sha256(pdf).hexdigest()
    with UnitOfWork(engine) as uow:
        uow.session.add(AppUser(email="op@example.com", role="user", status="approved"))
        uow.session.flush()
        actor = AuditActor(user_id=1, email="op@example.com", role="user")
        with pytest.raises(ApplicationValidationError) as exc_info:
            ExtractionJobService(uow.session, store, actor=actor).create_process_pdf_job(
                content=pdf,
                filename="policy.pdf",
                content_type="application/pdf",
                sha256=sha,
                idempotency_key="upload-doc-type",
                requested_policy_type="commercial_auto",
                requested_document_type="quote",
            )

    assert exc_info.value.field_errors[0].field == "requested_document_type"


def test_create_process_pdf_job_stores_requested_document_type(tmp_path):
    engine = init_db(str(tmp_path / "extract-jobs-doc-type-ok.db"))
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
            idempotency_key="upload-doc-type-ok",
            requested_policy_type="commercial_auto",
            requested_document_type="certificate_of_insurance",
        )
        job = ExtractionJobService(uow.session, store, actor=actor).operations.get(
            str(created.snapshot.job_id)
        )
        assert job.request_json["requested_document_type"] == "certificate_of_insurance"
        uow.commit()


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
        session.commit()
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

        service = ExtractionJobService(
            uow.session, store, actor=AuditActor(user_id=1, email="op@example.com", role="user")
        )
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
        assert review.can_skip is False


def test_skip_review_without_result_artifact_removes_job_from_queue(tmp_path):
    engine = init_db(str(tmp_path / "extract-skip-miss.db"))
    store = InMemoryArtifactStore()
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="skip-miss")
    _execute_with_payload(engine, store, job_uuid, _saveable_payload(policy_number="POL-SKIP-MISS"))

    with UnitOfWork(engine) as uow:
        job = JobOperationsService(uow.session).get(job_uuid)
        result_art = JobOperationsService(uow.session).result_artifact_for_job(job)
        assert result_art is not None
        store.delete(str(result_art.storage_key))
        review = ExtractionJobService(uow.session, store, actor=_actor()).get_review_for_job(
            job_uuid
        )
        assert review is not None
        assert review.available is False
        assert review.can_skip is True

    with UnitOfWork(engine) as uow:
        result = _review_service(uow.session, store).skip_review(
            job_uuid, idempotency_key="skip-missing-snapshot"
        )
        uow.commit()

    assert result.disposition == "discarded"
    with UnitOfWork(engine) as uow:
        job = JobOperationsService(uow.session).get(job_uuid)
        assert job.result_summary_json["review_disposition"] == "discarded"
        replay = _review_service(uow.session, store).skip_review(
            job_uuid, idempotency_key="skip-missing-snapshot"
        )
        assert replay.disposition == "discarded"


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


def test_discard_failed_job_deletes_transient_artifacts_and_is_idempotent(tmp_path):
    engine = init_db(str(tmp_path / "extract-discard-failed.db"))
    store = InMemoryArtifactStore()
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="discard-failed")

    executor = ExtractionJobExecutor(
        engine,
        store,
        malware_scanner=AllowAllMalwareScanner(),
        api_key="test-key",
        process_pdf=lambda *a, **k: ({}, {}, "provider failed"),
    )
    assert executor.execute(job_uuid) is False

    with UnitOfWork(engine) as uow:
        service = ExtractionJobService(uow.session, store, actor=_actor())
        first = service.discard_failed_job(job_uuid)
        second = service.discard_failed_job(job_uuid)
        assert first.status == JobStatus.CANCELLED
        assert second.status == JobStatus.CANCELLED
        uow.commit()

    with UnitOfWork(engine) as uow:
        job = JobOperationsService(uow.session).get(job_uuid)
        assert job.status == JobStatus.CANCELLED.value
        assert job.error_code == "discarded_by_user"
        artifacts = uow.session.query(Artifact).filter(Artifact.job_id == job.id).all()
        assert artifacts
        assert all(artifact.status == ArtifactStatus.DELETED.value for artifact in artifacts)
        for artifact in artifacts:
            with pytest.raises(ArtifactNotFoundError):
                store.get(artifact.storage_key)


def test_discard_succeeded_job_requires_review_state_token(tmp_path):
    engine = init_db(str(tmp_path / "extract-discard-succeeded-token.db"))
    store = InMemoryArtifactStore()
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="discard-succeeded-token")
    payload = {
        "extractable": True,
        "document_type": "declarations_page",
        "classification": {
            "policy_type": "commercial_auto",
            "document_type": "declarations_page",
        },
        "policy": {
            "policy_number": "POL-DISCARD-1",
            "insured_name": "Discard Fleet LLC",
            "carrier_name": "Northwind Mutual",
            "effective_date": "2026-01-01",
            "expiration_date": "2027-01-01",
        },
        "coverages": [
            {"coverage_code": "AUTO_LIAB_CSL", "limits": {"combined_single_limit": 1000000}}
        ],
    }

    executor = ExtractionJobExecutor(
        engine,
        store,
        malware_scanner=AllowAllMalwareScanner(),
        api_key="test-key",
        process_pdf=lambda *a, **k: (payload, {"model": "gemini-test", "cost": 0.0}, None),
    )
    assert executor.execute(job_uuid) is True

    with UnitOfWork(engine) as uow:
        service = ExtractionJobService(uow.session, store, actor=_actor())
        with pytest.raises(StaleVersionError):
            service.discard_failed_job(job_uuid)
        with pytest.raises(StaleVersionError):
            service.discard_failed_job(job_uuid, expected_state_token="")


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
    with pytest.raises(UnsupportedMediaError):
        validate_pdf_structure(b"not-a-pdf")


def test_pdf_page_limit_accepts_fifty_and_rejects_fifty_one():
    writer = PdfWriter()
    for _ in range(50):
        writer.add_blank_page(width=72, height=72)
    buffer = BytesIO()
    writer.write(buffer)
    assert validate_pdf_structure(buffer.getvalue()) == 50
    writer.add_blank_page(width=72, height=72)
    buffer = BytesIO()
    writer.write(buffer)
    with pytest.raises(UnsupportedMediaError, match="contains 51 pages.*maximum is 50 pages"):
        validate_pdf_structure(buffer.getvalue())


def test_fail_closed_scanner_raises():
    with pytest.raises(MalwareScannerUnavailableError):
        FailClosedMalwareScanner().scan(storage_key="x", content=b"%PDF", sha256="a" * 64)


def test_save_review_for_job_creates_policy(tmp_path):
    engine = init_db(str(tmp_path / "extract-save.db"))
    store = InMemoryArtifactStore()
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="save-create")
    _execute_with_payload(engine, store, job_uuid, _saveable_payload(policy_number="POL-SAVE-1"))

    with UnitOfWork(engine) as uow:
        result = _save_review_for_job(uow.session, store, job_uuid, idempotency_key="save-key-1")
        uow.commit()

    assert result.success is True
    assert result.created is True
    assert result.disposition == "saved"
    assert result.policy_id is not None

    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, int(result.policy_id))
        assert policy is not None
        assert policy.policy_number == "POL-SAVE-1"
        job = JobOperationsService(uow.session).get(job_uuid)
        assert job.result_summary_json["review_disposition"] == "saved"
        assert job.result_summary_json["review_idempotency_key"] == "save-key-1"
        assert job.result_summary_json["policy_id"] == result.policy_id


def test_create_failure_before_disposition_rolls_back_entire_job_save(
    tmp_path,
    monkeypatch,
):
    engine = init_db(str(tmp_path / "extract-create-atomic.db"))
    store = InMemoryArtifactStore()
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="atomic-create")
    _execute_with_payload(
        engine,
        store,
        job_uuid,
        _saveable_payload(policy_number="POL-ATOMIC-CREATE"),
    )

    monkeypatch.setattr(
        ExtractionJobService,
        "_after_policy_review_saved",
        lambda *_args: (_ for _ in ()).throw(RuntimeError("injected disposition failure")),
    )
    with pytest.raises(RuntimeError, match="injected disposition failure"):
        with UnitOfWork(engine) as uow:
            _save_review_for_job(
                uow.session,
                store,
                job_uuid,
                idempotency_key="atomic-create-save",
            )

    with UnitOfWork(engine) as uow:
        job = JobOperationsService(uow.session).get(job_uuid)
        run = uow.session.get(
            ExtractionRun,
            int(job.result_summary_json["extraction_run_id"]),
        )
        result_artifact = JobOperationsService(uow.session).result_artifact_for_job(job)
        assert uow.session.query(Policy).filter_by(policy_number="POL-ATOMIC-CREATE").count() == 0
        assert uow.session.query(PolicyRevision).count() == 0
        assert run.policy_id is None
        assert run.document_id is None
        assert "review_disposition" not in job.result_summary_json
        assert result_artifact.status == ArtifactStatus.READY.value
        assert store.get(result_artifact.storage_key)


@pytest.mark.postgres
def test_postgres_failure_before_disposition_rolls_back_entire_job_save(
    postgres_database_factory,
    monkeypatch,
):
    import sqlalchemy as sa
    from alembic.config import Config

    from alembic import command

    database_url = postgres_database_factory()
    monkeypatch.setenv("DATABASE_URL", database_url)
    command.upgrade(Config("alembic.ini"), "head")
    engine = sa.create_engine(database_url)
    store = InMemoryArtifactStore()
    try:
        job_uuid, _ = _seed_user_and_job(
            engine,
            store,
            idempotency_key="pg-atomic-create",
        )
        _execute_with_payload(
            engine,
            store,
            job_uuid,
            _saveable_payload(policy_number="PG-POL-ATOMIC-CREATE"),
        )
        monkeypatch.setattr(
            ExtractionJobService,
            "_after_policy_review_saved",
            lambda *_args: (_ for _ in ()).throw(RuntimeError("injected disposition failure")),
        )

        with pytest.raises(RuntimeError, match="injected disposition failure"):
            with UnitOfWork(engine) as uow:
                _save_review_for_job(
                    uow.session,
                    store,
                    job_uuid,
                    idempotency_key="pg-atomic-create-save",
                )

        with UnitOfWork(engine) as uow:
            job = JobOperationsService(uow.session).get(job_uuid)
            run = uow.session.get(
                ExtractionRun,
                int(job.result_summary_json["extraction_run_id"]),
            )
            assert (
                uow.session.query(Policy).filter_by(policy_number="PG-POL-ATOMIC-CREATE").count()
                == 0
            )
            assert uow.session.query(PolicyRevision).count() == 0
            assert run.policy_id is None
            assert run.document_id is None
            assert "review_disposition" not in job.result_summary_json
    finally:
        engine.dispose()


def test_commit_failure_keeps_review_artifacts_available(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "extract-commit-artifact-atomic.db"))
    store = InMemoryArtifactStore()
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="atomic-commit")
    _execute_with_payload(
        engine,
        store,
        job_uuid,
        _saveable_payload(policy_number="POL-ATOMIC-COMMIT"),
    )

    with pytest.raises(RuntimeError, match="injected commit failure"):
        with UnitOfWork(engine) as uow:
            _save_review_for_job(
                uow.session,
                store,
                job_uuid,
                idempotency_key="atomic-commit-save",
            )
            monkeypatch.setattr(
                uow.session,
                "commit",
                lambda: (_ for _ in ()).throw(RuntimeError("injected commit failure")),
            )
            uow.commit()

    with UnitOfWork(engine) as uow:
        job = JobOperationsService(uow.session).get(job_uuid)
        artifacts = uow.session.query(Artifact).filter_by(job_id=job.id).all()
        assert "review_disposition" not in job.result_summary_json
        assert uow.session.query(Policy).filter_by(policy_number="POL-ATOMIC-COMMIT").count() == 0
        assert all(artifact.status == ArtifactStatus.READY.value for artifact in artifacts)
        assert all(store.get(artifact.storage_key) for artifact in artifacts)


def test_update_failure_before_disposition_rolls_back_policy_and_revision(
    tmp_path,
    monkeypatch,
):
    engine = init_db(str(tmp_path / "extract-update-atomic.db"))
    store = InMemoryArtifactStore()
    initial = _saveable_payload(policy_number="POL-ATOMIC-UPDATE")
    first_job, _ = _seed_user_and_job(engine, store, idempotency_key="atomic-update-first")
    _execute_with_payload(engine, store, first_job, initial)
    with UnitOfWork(engine) as uow:
        first = _save_review_for_job(
            uow.session,
            store,
            first_job,
            idempotency_key="atomic-update-first-save",
        )
        uow.commit()

    changed = _saveable_payload(policy_number="POL-ATOMIC-UPDATE")
    changed["policy"]["premium"] = "$9,999"
    retry_job, _ = _seed_user_and_job(engine, store, idempotency_key="atomic-update-retry")
    _execute_with_payload(engine, store, retry_job, changed)
    monkeypatch.setattr(
        ExtractionJobService,
        "_after_policy_review_saved",
        lambda *_args: (_ for _ in ()).throw(RuntimeError("injected disposition failure")),
    )

    with pytest.raises(RuntimeError, match="injected disposition failure"):
        with UnitOfWork(engine) as uow:
            _save_review_for_job(
                uow.session,
                store,
                retry_job,
                idempotency_key="atomic-update-retry-save",
                reviewed_diff_token=_review_service(uow.session, store)
                .get_review_for_job(retry_job)
                .reviewed_diff_token,
                confirm_existing_update=True,
            )

    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, int(first.policy_id))
        job = JobOperationsService(uow.session).get(retry_job)
        run = uow.session.get(
            ExtractionRun,
            int(job.result_summary_json["extraction_run_id"]),
        )
        assert policy.premium != "$9,999"
        assert (
            uow.session.query(PolicyRevision)
            .filter_by(policy_term_id=policy.policy_term_id)
            .count()
            == 1
        )
        assert run.policy_id is None
        assert run.document_id is None
        assert "review_disposition" not in job.result_summary_json


def test_related_policy_save_cleans_job_artifacts_after_commit(tmp_path):
    engine = init_db(str(tmp_path / "extract-related-cleanup.db"))
    store = InMemoryArtifactStore()
    with UnitOfWork(engine) as uow:
        parent = PolicyReviewService(uow.session).save_reviewed(
            _saveable_payload(policy_number="POL-REL-PARENT"),
            commit=False,
        )
        assert parent.success is True
        parent_id = int(
            uow.session.query(Policy).filter_by(policy_number="POL-REL-PARENT").one().id
        )
        uow.commit()

    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="related-save")
    _execute_with_payload(
        engine,
        store,
        job_uuid,
        _saveable_payload(policy_number="POL-REL-CHILD"),
    )
    with UnitOfWork(engine) as uow:
        result = _save_review_for_job(
            uow.session,
            store,
            job_uuid,
            idempotency_key="related-save-key",
            related_policy_id=parent_id,
            relationship_type="related",
        )
        uow.commit()

    assert result.success is True
    with UnitOfWork(engine) as uow:
        job = JobOperationsService(uow.session).get(job_uuid)
        artifacts = uow.session.query(Artifact).filter_by(job_id=job.id).all()
        assert (
            uow.session.query(PolicyRelationship).filter_by(related_policy_id=parent_id).count()
            == 1
        )
        assert all(artifact.status == ArtifactStatus.DELETED.value for artifact in artifacts)
        for artifact in artifacts:
            with pytest.raises(ArtifactNotFoundError):
                store.get(artifact.storage_key)


def test_save_review_exact_noop_leaves_no_prohibited_rows(tmp_path):
    engine = init_db(str(tmp_path / "extract-noop.db"))
    store = InMemoryArtifactStore()
    payload = _saveable_payload(policy_number="POL-NOOP-1")

    job1, _ = _seed_user_and_job(engine, store, idempotency_key="noop-1")
    _execute_with_payload(engine, store, job1, payload)
    with UnitOfWork(engine) as uow:
        first = _save_review_for_job(uow.session, store, job1, idempotency_key="noop-save-1")
        uow.commit()
    assert first.disposition == "saved"
    policy_id = int(first.policy_id)

    with UnitOfWork(engine) as uow:
        docs_before = uow.session.query(Document).filter_by(policy_id=policy_id).count()
        history_before = uow.session.query(PolicyHistory).filter_by(policy_id=policy_id).count()

    job2, _ = _seed_user_and_job(engine, store, idempotency_key="noop-2")
    _execute_with_payload(engine, store, job2, payload)
    with UnitOfWork(engine) as uow:
        job = JobOperationsService(uow.session).get(job2)
        run_id = int(job.result_summary_json["extraction_run_id"])
        second = _save_review_for_job(uow.session, store, job2, idempotency_key="noop-save-2")
        uow.commit()

    assert second.success is True
    assert second.disposition == "noop_acknowledged"
    assert second.policy_id == policy_id

    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(PolicyHistory).filter_by(policy_id=policy_id).count()
            == history_before
        )
        assert uow.session.query(Document).filter_by(policy_id=policy_id).count() == docs_before
        assert uow.session.query(ExtractedField).filter_by(extraction_run_id=run_id).count() == 0
        job = JobOperationsService(uow.session).get(job2)
        assert job.result_summary_json["review_disposition"] == "noop_acknowledged"


def test_save_reviewed_and_job_save_share_exact_duplicate_noop(tmp_path):
    engine = init_db(str(tmp_path / "extract-shared-noop.db"))
    store = InMemoryArtifactStore()
    payload = _saveable_payload(policy_number="POL-SHARED-NOOP")

    first_job, _ = _seed_user_and_job(engine, store, idempotency_key="shared-noop-1")
    _execute_with_payload(engine, store, first_job, payload)
    with UnitOfWork(engine) as uow:
        first = _save_review_for_job(
            uow.session, store, first_job, idempotency_key="shared-noop-save-1"
        )
        uow.commit()
    assert first.disposition == "saved"
    policy_id = int(first.policy_id)

    with UnitOfWork(engine) as uow:
        docs_before = uow.session.query(Document).filter_by(policy_id=policy_id).count()
        history_before = uow.session.query(PolicyHistory).filter_by(policy_id=policy_id).count()

    with UnitOfWork(engine) as uow:
        reviewed = PolicyReviewService(uow.session, actor=_actor()).save_reviewed(
            payload,
            commit=False,
        )
        uow.commit()
    assert reviewed.success is True
    assert reviewed.updated_existing is False
    assert "no changes" in reviewed.message.lower()

    second_job, _ = _seed_user_and_job(engine, store, idempotency_key="shared-noop-2")
    _execute_with_payload(engine, store, second_job, payload)
    with UnitOfWork(engine) as uow:
        job = JobOperationsService(uow.session).get(second_job)
        run_id = int(job.result_summary_json["extraction_run_id"])
        second = _save_review_for_job(
            uow.session, store, second_job, idempotency_key="shared-noop-save-2"
        )
        uow.commit()

    assert second.success is True
    assert second.disposition == "noop_acknowledged"
    assert second.policy_id == policy_id

    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(PolicyHistory).filter_by(policy_id=policy_id).count()
            == history_before
        )
        assert uow.session.query(Document).filter_by(policy_id=policy_id).count() == docs_before
        assert uow.session.query(ExtractedField).filter_by(extraction_run_id=run_id).count() == 0


def test_noop_review_failure_before_disposition_rolls_back_link_audit_and_telemetry(
    tmp_path, monkeypatch
):
    engine = init_db(str(tmp_path / "extract-noop-atomic.db"))
    store = InMemoryArtifactStore()
    payload = _saveable_payload(policy_number="POL-NOOP-ATOMIC-1")

    first_job, _ = _seed_user_and_job(engine, store, idempotency_key="noop-atomic-first")
    _execute_with_payload(engine, store, first_job, payload)
    with UnitOfWork(engine) as uow:
        _save_review_for_job(
            uow.session, store, first_job, idempotency_key="noop-atomic-first-save"
        )
        uow.commit()

    retry_job, _ = _seed_user_and_job(engine, store, idempotency_key="noop-atomic-retry")
    _execute_with_payload(engine, store, retry_job, payload)
    with pytest.raises(RuntimeError, match="injected noop failure"), UnitOfWork(engine) as uow:
        monkeypatch.setattr(
            ExtractionJobService,
            "_after_noop_match_recorded",
            lambda *_args: (_ for _ in ()).throw(RuntimeError("injected noop failure")),
        )
        _save_review_for_job(
            uow.session, store, retry_job, idempotency_key="noop-atomic-retry-save"
        )

    with UnitOfWork(engine) as uow:
        job = JobOperationsService(uow.session).get(retry_job)
        run_id = int(job.result_summary_json["extraction_run_id"])
        run = uow.session.get(ExtractionRun, run_id)
        assert run.policy_id is None
        assert run.document_id is None
        assert "review_disposition" not in job.result_summary_json
        assert (
            uow.session.query(AuditEvent)
            .filter_by(action="extraction.noop_matched", correlation_id=run.correlation_id)
            .count()
            == 0
        )
        assert (
            uow.session.query(AppEvent)
            .filter_by(event_name="extraction_noop_matched", correlation_id=run.correlation_id)
            .count()
            == 0
        )


def test_exact_duplicate_review_actions_apply_customer_assignment_before_noop(tmp_path):
    engine = init_db(str(tmp_path / "extract-assignment-actions.db"))
    store = InMemoryArtifactStore()
    payload = _saveable_payload(policy_number="POL-ASSIGN-ACTION-1")

    first_job, _ = _seed_user_and_job(engine, store, idempotency_key="assign-first")
    _execute_with_payload(engine, store, first_job, payload)
    with UnitOfWork(engine) as uow:
        created = _save_review_for_job(
            uow.session, store, first_job, idempotency_key="assign-first-save"
        )
        customer = Customer(full_name="Ari Galli")
        uow.session.add(customer)
        uow.session.flush()
        customer_id = int(customer.id)
        uow.commit()
    assert created.disposition == "saved"

    confirm_job, _ = _seed_user_and_job(engine, store, idempotency_key="assign-confirm")
    _execute_with_payload(engine, store, confirm_job, payload)
    with UnitOfWork(engine) as uow:
        confirmed = _save_review_for_job(
            uow.session,
            store,
            confirm_job,
            idempotency_key="assign-confirm-save",
            confirm_customer_id=customer_id,
        )
        uow.commit()
    assert confirmed.disposition == "saved"

    unassign_job, _ = _seed_user_and_job(engine, store, idempotency_key="assign-unassign")
    _execute_with_payload(engine, store, unassign_job, payload)
    with UnitOfWork(engine) as uow:
        unassigned = _save_review_for_job(
            uow.session,
            store,
            unassign_job,
            idempotency_key="assign-unassign-save",
            deny_customer_match=True,
        )
        uow.commit()
    assert unassigned.disposition == "saved"

    create_job, _ = _seed_user_and_job(engine, store, idempotency_key="assign-create")
    _execute_with_payload(engine, store, create_job, payload)
    with UnitOfWork(engine) as uow:
        created_person = _save_review_for_job(
            uow.session,
            store,
            create_job,
            idempotency_key="assign-create-save",
            create_customer_name="Grace Hopper",
        )
        uow.commit()
    assert created_person.disposition == "saved"

    with UnitOfWork(engine) as uow:
        policy = uow.session.query(Policy).filter_by(policy_number="POL-ASSIGN-ACTION-1").one()
        assert policy.customer_id is not None
        assert uow.session.get(Customer, policy.customer_id).full_name == "Grace Hopper"
        for job_uuid in (confirm_job, unassign_job, create_job):
            job = JobOperationsService(uow.session).get(job_uuid)
            assert job.result_summary_json["review_disposition"] == "saved"


def test_skip_review_for_job_stamps_discarded(tmp_path):
    engine = init_db(str(tmp_path / "extract-skip.db"))
    store = InMemoryArtifactStore()
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="skip-1")
    _execute_with_payload(engine, store, job_uuid, _saveable_payload())

    with UnitOfWork(engine) as uow:
        result = _review_service(uow.session, store).skip_review(
            job_uuid, idempotency_key="skip-key-1"
        )
        uow.commit()

    assert result.disposition == "discarded"
    assert result.policy_id is None
    with UnitOfWork(engine) as uow:
        assert uow.session.query(Policy).count() == 0
        job = JobOperationsService(uow.session).get(job_uuid)
        assert job.result_summary_json["review_disposition"] == "discarded"
        assert job.result_summary_json["review_idempotency_key"] == "skip-key-1"


def test_save_review_idempotent_replay_and_conflict(tmp_path):
    engine = init_db(str(tmp_path / "extract-save-idem.db"))
    store = InMemoryArtifactStore()
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="idem-save")
    _execute_with_payload(engine, store, job_uuid, _saveable_payload(policy_number="POL-IDEM-1"))

    with UnitOfWork(engine) as uow:
        first = _save_review_for_job(uow.session, store, job_uuid, idempotency_key="same-key")
        replay = _save_review_for_job(uow.session, store, job_uuid, idempotency_key="same-key")
        with pytest.raises(IdempotencyConflictError):
            _save_review_for_job(uow.session, store, job_uuid, idempotency_key="other-key")
        uow.commit()

    assert first.created is True
    assert replay.created is False
    assert replay.disposition == first.disposition
    assert replay.policy_id == first.policy_id


def test_idempotent_replay_retries_failed_artifact_cleanup(tmp_path):
    engine = init_db(str(tmp_path / "extract-save-cleanup-retry.db"))
    store = InMemoryArtifactStore()
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="cleanup-retry")
    _execute_with_payload(
        engine,
        store,
        job_uuid,
        _saveable_payload(policy_number="POL-CLEANUP-RETRY"),
    )
    store.inject_failure("delete", count=1)

    with UnitOfWork(engine) as uow:
        first = _save_review_for_job(
            uow.session,
            store,
            job_uuid,
            idempotency_key="cleanup-retry-save",
        )
        uow.commit()

    with UnitOfWork(engine) as uow:
        job = JobOperationsService(uow.session).get(job_uuid)
        expired = (
            uow.session.query(Artifact)
            .filter_by(
                job_id=job.id,
                status=ArtifactStatus.EXPIRED.value,
            )
            .one()
        )
        assert expired.delete_error_code == "store_delete_failed"
        assert store.get(expired.storage_key)

    with UnitOfWork(engine) as uow:
        replay = _save_review_for_job(
            uow.session,
            store,
            job_uuid,
            idempotency_key="cleanup-retry-save",
        )
        uow.commit()

    assert first.created is True
    assert replay.created is False
    with UnitOfWork(engine) as uow:
        job = JobOperationsService(uow.session).get(job_uuid)
        artifacts = uow.session.query(Artifact).filter_by(job_id=job.id).all()
        assert all(artifact.status == ArtifactStatus.DELETED.value for artifact in artifacts)
        for artifact in artifacts:
            with pytest.raises(ArtifactNotFoundError):
                store.get(artifact.storage_key)


def test_skip_after_save_conflicts(tmp_path):
    engine = init_db(str(tmp_path / "extract-skip-conflict.db"))
    store = InMemoryArtifactStore()
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="skip-conflict")
    _execute_with_payload(engine, store, job_uuid, _saveable_payload(policy_number="POL-SC-1"))

    with UnitOfWork(engine) as uow:
        _save_review_for_job(uow.session, store, job_uuid, idempotency_key="save-first")
        with pytest.raises(IdempotencyConflictError):
            _review_service(uow.session, store).skip_review(job_uuid, idempotency_key="skip-later")
        uow.commit()


def test_save_rejects_non_extractable(tmp_path):
    engine = init_db(str(tmp_path / "extract-nonext.db"))
    store = InMemoryArtifactStore()
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="nonext")
    _execute_with_payload(
        engine,
        store,
        job_uuid,
        _saveable_payload(policy_number="POL-NE-1", extractable=False),
    )

    with UnitOfWork(engine) as uow:
        with pytest.raises(ApplicationValidationError, match="not extractable"):
            _save_review_for_job(uow.session, store, job_uuid, idempotency_key="save-ne")
        skipped = _review_service(uow.session, store).skip_review(
            job_uuid, idempotency_key="skip-ne"
        )
        uow.commit()

    assert skipped.disposition == "discarded"


def test_save_review_applies_policy_overrides(tmp_path):
    engine = init_db(str(tmp_path / "extract-override.db"))
    store = InMemoryArtifactStore()
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="override-1")
    _execute_with_payload(engine, store, job_uuid, _saveable_payload(policy_number="POL-OV-1"))

    with UnitOfWork(engine) as uow:
        result = _save_review_for_job(
            uow.session,
            store,
            job_uuid,
            idempotency_key="override-save",
            policy_overrides={
                "insured_name": "Edited Insured",
                "policy_number": "POL-OV-EDIT",
                "carrier_name": "Edited Carrier",
            },
        )
        uow.commit()

    assert result.success is True
    assert result.disposition == "saved"
    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, int(result.policy_id))
        assert policy.insured_name == "Edited Insured"
        assert policy.policy_number == "POL-OV-EDIT"
        assert policy.carrier_name == "Edited Carrier"


def test_save_review_rejects_unknown_override_keys(tmp_path):
    engine = init_db(str(tmp_path / "extract-unknown-ov.db"))
    store = InMemoryArtifactStore()
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="unknown-ov")
    _execute_with_payload(engine, store, job_uuid, _saveable_payload(policy_number="POL-UNK-1"))

    with UnitOfWork(engine) as uow:
        with pytest.raises(ApplicationValidationError, match="not editable"):
            _save_review_for_job(
                uow.session,
                store,
                job_uuid,
                idempotency_key="bad-ov",
                policy_overrides={"insured_name": "Ok", "secret_field": "nope"},
            )


def test_save_review_identical_overrides_still_noop(tmp_path):
    engine = init_db(str(tmp_path / "extract-ov-noop.db"))
    store = InMemoryArtifactStore()
    payload = _saveable_payload(policy_number="POL-OV-NOOP")
    job1, _ = _seed_user_and_job(engine, store, idempotency_key="ov-noop-1")
    _execute_with_payload(engine, store, job1, payload)
    with UnitOfWork(engine) as uow:
        first = _save_review_for_job(uow.session, store, job1, idempotency_key="ov-noop-save-1")
        uow.commit()
    policy_id = int(first.policy_id)

    with UnitOfWork(engine) as uow:
        history_before = uow.session.query(PolicyHistory).filter_by(policy_id=policy_id).count()

    job2, _ = _seed_user_and_job(engine, store, idempotency_key="ov-noop-2")
    _execute_with_payload(engine, store, job2, payload)
    with UnitOfWork(engine) as uow:
        job = JobOperationsService(uow.session).get(job2)
        run_id = int(job.result_summary_json["extraction_run_id"])
        second = _save_review_for_job(
            uow.session,
            store,
            job2,
            idempotency_key="ov-noop-save-2",
            policy_overrides={
                "insured_name": "Ada Lovelace",
                "policy_number": "POL-OV-NOOP",
                "carrier_name": "Example Mutual",
            },
        )
        uow.commit()

    assert second.disposition == "noop_acknowledged"
    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(PolicyHistory).filter_by(policy_id=policy_id).count()
            == history_before
        )
        assert uow.session.query(ExtractedField).filter_by(extraction_run_id=run_id).count() == 0


def test_save_review_applies_vehicle_collection_overrides(tmp_path):
    from core.application.dto.extraction_review import ReviewCollectionOverrides

    engine = init_db(str(tmp_path / "extract-coll-ov.db"))
    store = InMemoryArtifactStore()
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="coll-ov-1")
    _execute_with_payload(engine, store, job_uuid, _saveable_payload(policy_number="POL-COLL-1"))

    collections = ReviewCollectionOverrides(
        vehicles=[
            {
                "year": 2021,
                "make": "Freightliner",
                "model": "Cascadia",
                "vin": "1FTFW1ET5DFC10312",
                "gvw": 33000,
                "type": "Truck",
                "chassis": None,
                "body": None,
            }
        ],
        drivers=[],
        interests=[],
    )
    with UnitOfWork(engine) as uow:
        result = _save_review_for_job(
            uow.session,
            store,
            job_uuid,
            idempotency_key="coll-ov-save",
            collection_overrides=collections,
        )
        uow.commit()

    assert result.success is True
    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, int(result.policy_id))
        assert len(policy.vehicles) == 1
        assert policy.vehicles[0].vin == "1FTFW1ET5DFC10312"
        assert policy.vehicles[0].year == 2021


def test_save_review_rejects_invalid_collection_overrides(tmp_path):
    from core.application.dto.extraction_review import ReviewCollectionOverrides

    engine = init_db(str(tmp_path / "extract-coll-bad.db"))
    store = InMemoryArtifactStore()
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="coll-bad-1")
    _execute_with_payload(engine, store, job_uuid, _saveable_payload(policy_number="POL-COLL-BAD"))

    bad = ReviewCollectionOverrides(
        vehicles=[],
        vehicle_errors={0: {"year": "Enter a valid model year."}},
    )
    with UnitOfWork(engine) as uow:
        with pytest.raises(ApplicationValidationError, match="inventory"):
            _save_review_for_job(
                uow.session,
                store,
                job_uuid,
                idempotency_key="coll-bad-save",
                collection_overrides=bad,
            )


def test_review_draft_upsert_survives_reload_and_stale_version(tmp_path):
    engine = init_db(str(tmp_path / "extract-draft.db"))
    store = InMemoryArtifactStore()
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="draft-1")
    payload = _saveable_payload(policy_number="POL-DRAFT-1")
    payload["vehicles"] = [{"year": 2020, "make": "Freightliner", "vin": "1" * 17}]
    _execute_with_payload(engine, store, job_uuid, payload)

    with UnitOfWork(engine) as uow:
        service = ExtractionJobService(uow.session, store, actor=_actor())
        first = service.upsert_review_draft(
            job_uuid,
            expected_draft_version=0,
            policy_overrides={"insured_name": "Draft Name", "policy_number": "POL-DRAFT-1"},
        )
        assert first.draft_version == 1
        assert first.has_draft is True
        assert any(
            field.name == "insured_name" and field.value == "Draft Name"
            for field in first.editable_policy_fields
        )
        uow.commit()

    with UnitOfWork(engine) as uow:
        service = ExtractionJobService(uow.session, store, actor=_actor())
        reloaded = service.get_review_for_job(job_uuid)
        assert reloaded is not None
        assert reloaded.draft_version == 1
        assert any(
            field.name == "insured_name" and field.value == "Draft Name"
            for field in reloaded.editable_policy_fields
        )
        result_art = JobOperationsService(uow.session).result_artifact_for_job(
            JobOperationsService(uow.session).get(job_uuid)
        )
        assert result_art is not None
        original = store.get(result_art.storage_key)
        assert b"Ada Lovelace" in original
        assert b"Draft Name" not in original

        with pytest.raises(StaleVersionError):
            service.upsert_review_draft(
                job_uuid,
                expected_draft_version=0,
                policy_overrides={"insured_name": "Stale"},
            )

        second = service.upsert_review_draft(
            job_uuid,
            expected_draft_version=1,
            policy_overrides={"insured_name": "Draft Name Two", "policy_number": "POL-DRAFT-1"},
        )
        assert second.draft_version == 2
        uow.commit()

    with UnitOfWork(engine) as uow:
        service = ExtractionJobService(uow.session, store, actor=_actor())
        discarded = _review_service(uow.session, store).discard_review_draft(job_uuid)
        assert discarded.draft_version == 0
        assert discarded.has_draft is False
        assert any(
            field.name == "insured_name" and field.value == "Ada Lovelace"
            for field in discarded.editable_policy_fields
        )
        uow.commit()


def test_save_review_applies_server_draft_then_clears(tmp_path):
    engine = init_db(str(tmp_path / "extract-draft-save.db"))
    store = InMemoryArtifactStore()
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="draft-save-1")
    _execute_with_payload(
        engine, store, job_uuid, _saveable_payload(policy_number="POL-DRAFT-SAVE")
    )

    with UnitOfWork(engine) as uow:
        service = ExtractionJobService(uow.session, store, actor=_actor())
        service.upsert_review_draft(
            job_uuid,
            expected_draft_version=0,
            policy_overrides={
                "insured_name": "From Draft",
                "policy_number": "POL-DRAFT-SAVE",
                "carrier_name": "Example Mutual",
            },
        )
        result = _save_review_for_job(
            uow.session,
            store,
            job_uuid,
            idempotency_key="draft-save-key",
            policy_overrides=None,
        )
        uow.commit()

    assert result.success is True
    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, int(result.policy_id))
        assert policy is not None
        assert policy.insured_name == "From Draft"
        job = JobOperationsService(uow.session).get(job_uuid)
        assert "review_draft_version" not in (job.result_summary_json or {})
        assert JobOperationsService(uow.session).draft_artifact_for_job(job) is None
        result_art = JobOperationsService(uow.session).result_artifact_for_job(job)
        assert result_art.status == ArtifactStatus.DELETED.value
        with pytest.raises(ArtifactNotFoundError):
            store.get(result_art.storage_key)


def test_skip_review_clears_draft(tmp_path):
    engine = init_db(str(tmp_path / "extract-draft-skip.db"))
    store = InMemoryArtifactStore()
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="draft-skip-1")
    _execute_with_payload(
        engine, store, job_uuid, _saveable_payload(policy_number="POL-DRAFT-SKIP")
    )

    with UnitOfWork(engine) as uow:
        service = ExtractionJobService(uow.session, store, actor=_actor())
        service.upsert_review_draft(
            job_uuid,
            expected_draft_version=0,
            policy_overrides={"insured_name": "Will Discard"},
        )
        _review_service(uow.session, store).skip_review(job_uuid, idempotency_key="skip-draft")
        uow.commit()

    with UnitOfWork(engine) as uow:
        job = JobOperationsService(uow.session).get(job_uuid)
        assert job.result_summary_json["review_disposition"] == "discarded"
        assert "review_draft_version" not in (job.result_summary_json or {})
        assert JobOperationsService(uow.session).draft_artifact_for_job(job) is None


def test_list_recent_jobs_returns_actor_jobs_newest_first(tmp_path):
    engine = init_db(str(tmp_path / "extract-list.db"))
    store = InMemoryArtifactStore()
    first_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="list-first")
    second_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="list-second")

    with UnitOfWork(engine) as uow:
        jobs = ExtractionJobService(uow.session, store, actor=_actor()).list_recent_jobs(limit=10)

    assert [str(job.snapshot.job_id) for job in jobs] == [second_uuid, first_uuid]
    assert all(job.display_filename == "policy.pdf" for job in jobs)


def test_list_recent_jobs_scopes_to_actor(tmp_path):
    engine = init_db(str(tmp_path / "extract-list-scope.db"))
    store = InMemoryArtifactStore()
    _job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="list-scope-1")

    other_actor = AuditActor(user_id=999, email="other@example.com", role="user")
    with UnitOfWork(engine) as uow:
        uow.session.add(AppUser(email="other@example.com", role="user", status="approved"))
        uow.session.flush()
        jobs = ExtractionJobService(uow.session, store, actor=other_actor).list_recent_jobs()

    assert jobs == []


def test_corpus_jobs_are_hidden_from_process_policies_list_and_detail(tmp_path):
    engine = init_db(str(tmp_path / "extract-corpus-isolate.db"))
    store = InMemoryArtifactStore()
    operational_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="op-1")
    pdf = _minimal_pdf()
    sha = hashlib.sha256(pdf).hexdigest()
    intake = validate_corpus_intake(
        policy_type="commercial_auto",
        document_type="declarations_page",
        carrier="progressive",
        tier="sanitized",
        scanned=False,
        compare_mode="structured",
        source_filename="dec.pdf",
        state="MA",
    )
    with UnitOfWork(engine) as uow:
        user = uow.session.query(AppUser).filter_by(email="op@example.com").one()
        actor = AuditActor(user_id=int(user.id), email=user.email, role=user.role)
        service = ExtractionJobService(uow.session, store, actor=actor)
        corpus = service.create_corpus_pdf_job(
            content=pdf,
            filename="dec.pdf",
            content_type="application/pdf",
            sha256=sha,
            idempotency_key="corpus-1",
            intake=intake,
        )
        corpus_uuid = str(corpus.snapshot.job_id)
        listed = service.list_recent_jobs()
        corpus_listed = service.list_corpus_jobs()
        assert [str(job.snapshot.job_id) for job in listed] == [operational_uuid]
        assert [str(job.snapshot.job_id) for job in corpus_listed] == [corpus_uuid]
        assert service.detail(corpus_uuid) is None
        assert service.corpus_detail(operational_uuid) is None
        detail = service.corpus_detail(corpus_uuid)
        assert detail is not None
        assert detail.purpose == "evaluation_corpus"
        assert detail.corpus["carrier"] == "progressive"
        assert detail.corpus["tier"] == "sanitized"
        assert detail.corpus["compare_mode"] == "structured"
        uow.commit()


def test_cancel_job_marks_queued_job_cancelled(tmp_path):
    engine = init_db(str(tmp_path / "extract-cancel.db"))
    store = InMemoryArtifactStore()
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="cancel-1")

    with UnitOfWork(engine) as uow:
        snapshot = ExtractionJobService(uow.session, store, actor=_actor()).cancel_job(job_uuid)
        uow.commit()

    assert snapshot.status == JobStatus.CANCELLED
    with UnitOfWork(engine) as uow:
        job = JobOperationsService(uow.session).get(job_uuid)
        assert job.status == JobStatus.CANCELLED.value


def test_cancel_job_rejects_unknown_or_foreign_job(tmp_path):
    engine = init_db(str(tmp_path / "extract-cancel-missing.db"))
    store = InMemoryArtifactStore()
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="cancel-foreign")

    other_actor = AuditActor(user_id=999, email="other@example.com", role="user")
    with UnitOfWork(engine) as uow:
        uow.session.add(AppUser(email="other@example.com", role="user", status="approved"))
        uow.session.flush()
        with pytest.raises(ResourceNotFoundError):
            ExtractionJobService(uow.session, store, actor=other_actor).cancel_job(job_uuid)


def test_retry_failed_job_creates_new_job_reusing_source_pdf(tmp_path):
    engine = init_db(str(tmp_path / "extract-retry.db"))
    store = InMemoryArtifactStore()
    job_uuid, sha = _seed_user_and_job(engine, store, idempotency_key="retry-1")

    executor = ExtractionJobExecutor(
        engine,
        store,
        malware_scanner=AllowAllMalwareScanner(),
        api_key="test-key",
        process_pdf=lambda content, api_key, **kwargs: ({}, {}, "boom"),
    )
    assert executor.execute(job_uuid) is False
    with UnitOfWork(engine) as uow:
        job = JobOperationsService(uow.session).get(job_uuid)
        assert job.status == JobStatus.FAILED.value

    with UnitOfWork(engine) as uow:
        created = ExtractionJobService(uow.session, store, actor=_actor()).retry_failed_job(
            job_uuid,
            idempotency_key="retry-action-1",
        )
        uow.commit()
        new_job_uuid = str(created.snapshot.job_id)

    assert new_job_uuid != job_uuid
    assert created.snapshot.status == JobStatus.QUEUED
    with UnitOfWork(engine) as uow:
        ops = JobOperationsService(uow.session)
        new_job = ops.get(new_job_uuid)
        source = ops.source_artifact_for_job(new_job)
        assert source is not None
        assert source.status == ArtifactStatus.READY.value
        assert source.sha256 == sha
        assert store.get(source.storage_key) == store.get(
            ops.source_artifact_for_job(ops.get(job_uuid)).storage_key
        )


def test_retry_failed_job_replays_same_idempotency_key(tmp_path):
    engine = init_db(str(tmp_path / "extract-retry-idempotent.db"))
    store = InMemoryArtifactStore()
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="retry-idempotent")
    executor = ExtractionJobExecutor(
        engine,
        store,
        malware_scanner=AllowAllMalwareScanner(),
        api_key="test-key",
        process_pdf=lambda content, api_key, **kwargs: ({}, {}, "boom"),
    )
    assert executor.execute(job_uuid) is False

    with UnitOfWork(engine) as uow:
        service = ExtractionJobService(uow.session, store, actor=_actor())
        first = service.retry_failed_job(
            job_uuid,
            idempotency_key="retry-action-replay",
        )
        second = service.retry_failed_job(
            job_uuid,
            idempotency_key="retry-action-replay",
        )
        uow.commit()

    assert first.created is True
    assert second.created is False
    assert first.snapshot.job_id == second.snapshot.job_id
    with UnitOfWork(engine) as uow:
        retried = JobOperationsService(uow.session).get(str(first.snapshot.job_id))
        source = JobOperationsService(uow.session).source_artifact_for_job(retried)
        assert source is not None
        assert (
            uow.session.query(Artifact)
            .filter(Artifact.job_id == retried.id, Artifact.result_slot == "source")
            .count()
            == 1
        )


def test_executor_missing_api_key_fails_terminally_without_provider_records(tmp_path, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    def _must_not_be_called(self, *args, **kwargs):
        raise AssertionError("ExtractionService.process_pdf must not be called")

    monkeypatch.setattr(ExtractionService, "process_pdf", _must_not_be_called)

    engine = init_db(str(tmp_path / "extract-missing-key.db"))
    store = InMemoryArtifactStore()
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="missing-key")

    executor = ExtractionJobExecutor(
        engine,
        store,
        malware_scanner=AllowAllMalwareScanner(),
        api_key="",
    )
    assert executor.execute(job_uuid) is False

    with UnitOfWork(engine) as uow:
        ops = JobOperationsService(uow.session)
        job = ops.get(job_uuid)
        assert job.status == JobStatus.FAILED.value
        assert job.error_code == "extraction_api_key_missing"
        assert "extraction API key" in job.error_detail
        assert "retry" in job.error_detail
        source = ops.source_artifact_for_job(job)
        assert source is not None
        assert source.status == ArtifactStatus.READY.value
        assert uow.session.query(ExtractionRun).count() == 0
        assert uow.session.query(ApiUsage).count() == 0

        detail = ExtractionJobService(uow.session, store, actor=_actor()).detail(job_uuid)
        assert detail is not None
        assert detail.can_retry is True


def test_executor_unexpected_exception_logs_bounded_diagnostics(tmp_path):
    engine = init_db(str(tmp_path / "extract-unexpected-log.db"))
    store = InMemoryArtifactStore()
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="log-bounded")

    def exploding_process_pdf(content, api_key, **kwargs):
        raise ValueError("SENTINEL_PROVIDER_SECRET_9f3 leaked provider text")

    messages: list[str] = []
    sink_id = logger.add(lambda message: messages.append(str(message)), level="ERROR")
    try:
        executor = ExtractionJobExecutor(
            engine,
            store,
            malware_scanner=AllowAllMalwareScanner(),
            api_key="test-key",
            process_pdf=exploding_process_pdf,
        )
        assert executor.execute(job_uuid) is False
    finally:
        logger.remove(sink_id)

    joined = "\n".join(messages)
    assert job_uuid in joined
    assert "stage=extraction" in joined
    assert "exception_class=ValueError" in joined
    assert "error_code=extraction_failed" in joined
    assert "SENTINEL_PROVIDER_SECRET_9f3" not in joined

    with UnitOfWork(engine) as uow:
        job = JobOperationsService(uow.session).get(job_uuid)
        assert job.status == JobStatus.FAILED.value
        assert job.error_code == "extraction_failed"
        assert job.error_detail == "The document could not be extracted."


def test_retry_rejects_succeeded_or_running_job(tmp_path):
    engine = init_db(str(tmp_path / "extract-retry-invalid.db"))
    store = InMemoryArtifactStore()
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="retry-invalid")
    _execute_with_payload(engine, store, job_uuid, _saveable_payload(policy_number="POL-RETRY-1"))

    with UnitOfWork(engine) as uow, pytest.raises(OperationNotRetryableError):
        ExtractionJobService(uow.session, store, actor=_actor()).retry_failed_job(
            job_uuid,
            idempotency_key="retry-action-invalid",
        )


def test_executor_closes_precheck_scope_before_extraction_and_persists_later(tmp_path, monkeypatch):
    from core.application import extraction_jobs as extraction_jobs_module

    engine = init_db(str(tmp_path / "extract-uow-boundaries.db"))
    store = InMemoryArtifactStore()
    job_uuid, sha = _seed_user_and_job(engine, store, idempotency_key="uow-boundaries")
    events: list[tuple[str, int]] = []
    active_scopes = 0

    class RecordingUnitOfWork(UnitOfWork):
        def __enter__(self):
            nonlocal active_scopes
            result = super().__enter__()
            active_scopes += 1
            events.append(("enter", active_scopes))
            return result

        def __exit__(self, exc_type, exc_value, traceback):
            nonlocal active_scopes
            try:
                return super().__exit__(exc_type, exc_value, traceback)
            finally:
                active_scopes -= 1
                events.append(("exit", active_scopes))

    monkeypatch.setattr(extraction_jobs_module, "UnitOfWork", RecordingUnitOfWork)

    def fake_process_pdf(content, api_key, **kwargs):
        events.append(("extraction", active_scopes))
        assert active_scopes == 0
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
        session.commit()
        return (
            {
                "document_type": "policy",
                "policy": {"policy_number": "POL-UOW-1"},
            },
            {"source": "test", "correlation_id": correlation_id},
            None,
        )

    executor = ExtractionJobExecutor(
        engine,
        store,
        malware_scanner=AllowAllMalwareScanner(),
        api_key="test-key",
        process_pdf=fake_process_pdf,
    )
    assert executor.execute(job_uuid) is True
    assert active_scopes == 0

    extraction_index = next(index for index, event in enumerate(events) if event[0] == "extraction")
    assert events[extraction_index] == ("extraction", 0)
    assert events[extraction_index - 1] == ("exit", 0)
    assert events[extraction_index + 1] == ("enter", 1)

    with UnitOfWork(engine) as uow:
        job = JobOperationsService(uow.session).get(job_uuid)
        assert job.status == JobStatus.SUCCEEDED.value
        result_artifact = JobOperationsService(uow.session).result_artifact_for_job(job)
        assert result_artifact is not None
        assert result_artifact.status == ArtifactStatus.READY.value
        assert b"POL-UOW-1" in store.get(result_artifact.storage_key)


def test_executor_success_survives_poisoned_extraction_lifecycle_session(tmp_path):
    engine = init_db(str(tmp_path / "extract-poisoned-lifecycle.db"))
    store = InMemoryArtifactStore()
    job_uuid, sha = _seed_user_and_job(engine, store, idempotency_key="poisoned-lifecycle")
    run_ids: list[int] = []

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
        session.commit()
        run_id = int(run.id)
        run_ids.append(run_id)

        # The pipeline has already committed its durable result.  Simulate a
        # later best-effort lifecycle write failing and leaving the session in
        # SQLAlchemy's failed-transaction state before returning success.
        session.add(
            ExtractionRun(
                correlation_id=correlation_id,
                document_sha256=sha,
                status="started",
                started_at=datetime.utcnow(),
                steps_json=[],
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()
        assert session.in_transaction()
        return (
            {
                "document_type": "policy",
                "policy": {"policy_number": "POL-POISONED-LIFECYCLE"},
            },
            {"source": "test", "correlation_id": correlation_id},
            None,
        )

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
        assert job.result_summary_json["extraction_run_id"] == run_ids[0]
        result_artifact = JobOperationsService(uow.session).result_artifact_for_job(job)
        assert result_artifact is not None
        assert result_artifact.status == ArtifactStatus.READY.value
        assert b"POL-POISONED-LIFECYCLE" in store.get(result_artifact.storage_key)


def test_executor_cancels_in_precheck_scope_without_calling_extraction(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "extract-uow-cancel.db"))
    store = InMemoryArtifactStore()
    job_uuid, _sha = _seed_user_and_job(engine, store, idempotency_key="uow-cancel")
    checks = 0

    def cancel_on_second_check(_operations, _job_uuid):
        nonlocal checks
        checks += 1
        return checks == 2

    monkeypatch.setattr(
        JobOperationsService,
        "is_cancellation_requested",
        cancel_on_second_check,
    )
    process_pdf = lambda *args, **kwargs: pytest.fail(
        "extraction must not start after the cancellation precheck"
    )
    executor = ExtractionJobExecutor(
        engine,
        store,
        malware_scanner=AllowAllMalwareScanner(),
        api_key="test-key",
        process_pdf=process_pdf,
    )

    assert executor.execute(job_uuid) is True
    assert checks == 2
    with UnitOfWork(engine) as uow:
        job = JobOperationsService(uow.session).get(job_uuid)
        assert job.status == JobStatus.CANCELLED.value
        assert job.error_code == "cancelled"
        assert uow.session.query(ExtractionRun).count() == 0


def test_executor_soft_time_limit_marks_job_failed_with_timeout_code(tmp_path):
    from celery.exceptions import SoftTimeLimitExceeded

    engine = init_db(str(tmp_path / "extract-soft-timeout.db"))
    store = InMemoryArtifactStore()
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="soft-timeout")

    def slow_process_pdf(content, api_key, **kwargs):
        raise SoftTimeLimitExceeded()

    executor = ExtractionJobExecutor(
        engine,
        store,
        malware_scanner=AllowAllMalwareScanner(),
        api_key="test-key",
        process_pdf=slow_process_pdf,
    )
    assert executor.execute(job_uuid) is False

    with UnitOfWork(engine) as uow:
        job = JobOperationsService(uow.session).get(job_uuid)
        assert job.status == JobStatus.FAILED.value
        assert job.error_code == "extraction_timeout"
        assert job.error_detail == "The document took too long to extract."
        assert job.lease_token is None


def test_executor_reports_a_pdf_the_sandbox_refused_as_a_failed_job(tmp_path, monkeypatch):
    from core.platform.pdf_sandbox import UnsafePdfError
    from policyextract.pdf.sandbox import UNSAFE_PDF_MESSAGE

    engine = init_db(str(tmp_path / "extract-unsafe.db"))
    store = InMemoryArtifactStore()
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="unsafe-pdf")

    def refuse(content, **kwargs):
        raise UnsafePdfError(UNSAFE_PDF_MESSAGE)

    def must_not_extract(*args, **kwargs):
        raise AssertionError("an unsafe PDF must not reach extraction")

    monkeypatch.setattr("core.application.extraction_jobs.read_pdf", refuse)
    executor = ExtractionJobExecutor(
        engine,
        store,
        malware_scanner=AllowAllMalwareScanner(),
        api_key="test-key",
        process_pdf=must_not_extract,
    )
    assert executor.execute(job_uuid) is False

    with UnitOfWork(engine) as uow:
        ops = JobOperationsService(uow.session)
        job = ops.get(job_uuid)
        assert job.status == JobStatus.FAILED.value
        assert job.error_code == "unsafe_pdf"
        assert job.error_detail == UNSAFE_PDF_MESSAGE
        assert job.lease_token is None
        assert ops.source_artifact_for_job(job).status == ArtifactStatus.REJECTED.value
        assert uow.session.query(ExtractionRun).count() == 0


def test_executor_parses_the_pdf_once_and_hands_the_read_to_extraction(tmp_path, monkeypatch):
    from core.platform import pdf_sandbox

    engine = init_db(str(tmp_path / "extract-sandbox-once.db"))
    store = InMemoryArtifactStore()
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="sandbox-once")
    reads: list = []

    def counting_read(content, **kwargs):
        document = pdf_sandbox.read_pdf(content, **kwargs)
        reads.append(document)
        return document

    handed: dict = {}

    def fake_process_pdf(self, content, api_key, **kwargs):
        handed.update(kwargs)
        return ({}, {"source": "test"}, None)

    monkeypatch.setattr("core.application.extraction_jobs.read_pdf", counting_read)
    monkeypatch.setattr(ExtractionService, "process_pdf", fake_process_pdf)
    executor = ExtractionJobExecutor(
        engine,
        store,
        malware_scanner=AllowAllMalwareScanner(),
        api_key="test-key",
    )
    assert executor.execute(job_uuid) is True

    assert len(reads) == 1
    assert reads[0].page_count == 1
    assert handed["pdf_document"] is reads[0]


def test_create_process_pdf_job_caps_outstanding_jobs_per_user(tmp_path):
    from core.application.errors import TooManyRequestsError
    from web.errors import _application_status

    engine = init_db(str(tmp_path / "extract-outstanding-cap.db"))
    store = InMemoryArtifactStore()
    first_uuid, sha = _seed_user_and_job(engine, store, idempotency_key="cap-first")

    def _create(key: str, *, cap: int):
        with UnitOfWork(engine) as uow:
            user = uow.session.query(AppUser).filter_by(email="op@example.com").one()
            actor = AuditActor(user_id=int(user.id), email=user.email, role=user.role)
            service = ExtractionJobService(
                uow.session, store, actor=actor, max_outstanding_jobs_per_user=cap
            )
            created = service.create_process_pdf_job(
                content=_minimal_pdf(),
                filename="policy.pdf",
                content_type="application/pdf",
                sha256=sha,
                idempotency_key=key,
                force_refresh=True,
            )
            uow.commit()
            return created

    # One queued job already; a cap of 1 refuses the next upload...
    with pytest.raises(TooManyRequestsError) as raised:
        _create("cap-second", cap=1)
    assert _application_status(raised.value) == 429
    assert raised.value.error_code == "rate_limit.exceeded"
    with UnitOfWork(engine) as uow:
        assert uow.session.query(Job).count() == 1
        assert uow.session.query(Artifact).count() == 1  # nothing quarantined for the refusal

    # ...replaying the accepted upload's idempotency key is still a no-op, not a refusal...
    with UnitOfWork(engine) as uow:
        user = uow.session.query(AppUser).filter_by(email="op@example.com").one()
        actor = AuditActor(user_id=int(user.id), email=user.email, role=user.role)
        replay = ExtractionJobService(
            uow.session, store, actor=actor, max_outstanding_jobs_per_user=1
        ).create_process_pdf_job(
            content=_minimal_pdf(),
            filename="policy.pdf",
            content_type="application/pdf",
            sha256=sha,
            idempotency_key="cap-first",
        )
        assert replay.created is False
        assert str(replay.snapshot.job_id) == first_uuid

    # ...and a cap of 2 admits it.
    assert _create("cap-second", cap=2).created is True

    # Finished jobs do not count against the cap.
    with UnitOfWork(engine) as uow:
        for row in uow.session.query(Job).all():
            row.status = JobStatus.SUCCEEDED.value
        uow.commit()
    assert _create("cap-third", cap=1).created is True


def test_hydrated_review_preserves_block_from_rejected_coverages_and_blocks_queue_fast_save(
    tmp_path,
):
    from policyextract.products.personal_auto.validators import validate_personal_auto
    from policyextract.validation import build_validation_metadata

    engine = init_db(str(tmp_path / "rejected-coverages-gate.db"))
    store = InMemoryArtifactStore()
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="rejected-cov-gate")
    payload = _saveable_payload(policy_number="PA-REJ-1")
    payload["classification"] = {
        "policy_type": "personal_auto",
        "document_type": "declarations_page",
    }
    payload["policy"].update(
        policy_type="personal_auto",
        document_type="declarations_page",
        carrier_name="Acme Personal",
    )
    payload["coverages"] = [
        {
            "coverage_code": "AUTO_LIAB_CSL",
            "family": "auto_liability",
            "limit_structure": "csl",
            "limits": {"combined_single_limit": 500000},
        }
    ]
    payload["extraction_audit"] = {
        "rejected_coverages": [
            {"coverage_code": "BOGUS_COV", "reason": "Unknown Code: BOGUS_COV"},
            {
                "coverage_code": "CARGO_LEGAL_LIAB",
                "reason": "not_allowed_for_policy_type:personal_auto",
            },
            {
                "coverage_code": "COMP",
                "reason": "COMP: Deductible is required",
                "resolved_by_verification": True,
            },
        ]
    }
    payload["validation"] = build_validation_metadata(validate_personal_auto(payload))
    _execute_with_payload(engine, store, job_uuid, payload)

    with UnitOfWork(engine) as uow:
        service = _review_service(uow.session, store)
        review = service.get_review_for_job(job_uuid)
        assert review is not None
        assert review.system_review_disposition == "BLOCK"
        assert set(review.system_reason_codes) >= {
            "INVALID_COVERAGE_CODE",
            "DISALLOWED_COVERAGE_CODE",
        }
        assert [(item.coverage_code, item.reason_code) for item in review.rejected_coverages] == [
            ("BOGUS_COV", "UNKNOWN_COVERAGE_CODE"),
            ("CARGO_LEGAL_LIAB", "NOT_ALLOWED_FOR_POLICY_TYPE"),
        ]

        # Editing an unrelated field in a draft must not downgrade BLOCK to PASS.
        drafted = service.upsert_review_draft(
            job_uuid,
            expected_draft_version=0,
            policy_overrides={"insured_name": "Edited Insured"},
        )
        assert drafted.system_review_disposition == "BLOCK"
        assert len(drafted.rejected_coverages) == 2

        # Queue fast-save (require_pass=True) refuses BLOCK items with rejected coverages.
        with pytest.raises(ApplicationValidationError, match="requires review"):
            _save_review_for_job(
                uow.session,
                store,
                job_uuid,
                idempotency_key="queue-bypass-blocked",
                require_pass=True,
            )
        assert uow.session.query(Policy).count() == 0

        # Reviewing and saving explicitly from the review screen still works once inspected.
        saved = _save_review_for_job(
            uow.session,
            store,
            job_uuid,
            idempotency_key="review-save-ok",
            require_pass=False,
        )
        assert saved.disposition == "saved"
        assert uow.session.query(Policy).filter_by(policy_number="PA-REJ-1").count() == 1


def test_hydrated_review_preserves_unaddressed_source_findings_and_clears_repaired_ones(tmp_path):
    from policyextract.validation import (
        ValidationFinding,
        ValidationResult,
        build_validation_metadata,
    )

    engine = init_db(str(tmp_path / "source-findings-merge.db"))
    store = InMemoryArtifactStore()
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="source-merge-1")
    payload = _saveable_payload(policy_number="CA-MERGE-1")
    payload["document_type"] = "declarations_page"
    payload["classification"]["document_type"] = "declarations_page"
    payload["policy"].update(document_type="declarations_page", naic_number="999")
    payload["coverages"] = [
        {
            "coverage_code": "AUTO_LIAB_CSL",
            "family": "auto_liability",
            "limit_structure": "csl",
            "limits": {"combined_single_limit": 1000000},
        }
    ]
    payload["validation"] = build_validation_metadata(
        ValidationResult(
            (
                ValidationFinding(
                    "ERROR",
                    "INVALID_NAIC",
                    "policy.naic_number",
                    "policy[0]",
                    "NAIC number must be a five-digit code.",
                ),
                ValidationFinding(
                    "WARNING",
                    "PRODUCT_MISMATCH",
                    "classification.policy_type",
                    "classification[0]",
                    "User-selected and model-classified policy products disagree.",
                ),
            )
        )
    )
    _execute_with_payload(engine, store, job_uuid, payload)

    with UnitOfWork(engine) as uow:
        service = _review_service(uow.session, store)
        initial = service.get_review_for_job(job_uuid)
        assert initial is not None
        # Even though normalize_policy_naic_fields strips "999" from prepared_candidate,
        # the unedited INVALID_NAIC error must stay BLOCK until repaired.
        assert initial.system_review_disposition == "BLOCK"
        assert initial.system_reason_codes == ("INVALID_NAIC", "PRODUCT_MISMATCH")

        # Replacing an invalid NAIC with another invalid NAIC still stays BLOCK.
        still_bad = service.upsert_review_draft(
            job_uuid,
            expected_draft_version=0,
            policy_overrides={"naic_number": "888"},
        )
        assert still_bad.system_review_disposition == "BLOCK"
        assert still_bad.system_reason_codes == ("INVALID_NAIC", "PRODUCT_MISMATCH")

        # Fixing NAIC clears INVALID_NAIC while preserving unaddressed PRODUCT_MISMATCH.
        repaired_naic = service.upsert_review_draft(
            job_uuid,
            expected_draft_version=1,
            policy_overrides={"naic_number": "12345"},
        )
        assert repaired_naic.system_review_disposition == "REVIEW"
        assert repaired_naic.system_reason_codes == ("PRODUCT_MISMATCH",)


@pytest.mark.parametrize(
    ("initial_trigger", "edit", "reason"),
    [
        ("unknown", {"coverage_trigger": "occurrence"}, "AMBIGUOUS_GL_TRIGGER"),
        ("claims_made", {"coverage_trigger": "occurrence"}, "CLAIMS_MADE_MISSING_RETRO_DATE"),
        ("claims_made", {"retroactive_date": "2025-01-01"}, "CLAIMS_MADE_MISSING_RETRO_DATE"),
    ],
)
def test_gl_review_clears_only_revalidated_collection_and_detail_edits(
    tmp_path, initial_trigger, edit, reason
):
    from policyextract.products.general_liability.validators import validate_general_liability
    from policyextract.validation import build_validation_metadata

    engine = init_db(str(tmp_path / "gl-edits.db"))
    store = InMemoryArtifactStore()
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="gl-edits")
    payload = _saveable_payload()
    payload["document_type"] = "declarations_page"
    payload["classification"] = {
        "policy_type": "general_liability",
        "document_type": "declarations_page",
    }
    payload["policy"].update(payload["classification"])
    payload["product_data"] = {"general_liability": {"coverage_trigger": initial_trigger}}
    payload["vehicles"] = [{"vin": "1HGCM82633A004352"}]
    payload["coverages"] = [
        {
            "coverage_code": "GL_OCCURRENCE",
            "family": "general_liability",
            "limit_structure": "per_occurrence",
            "limits": {"per_occurrence": 1000000},
        }
    ]
    payload["validation"] = build_validation_metadata(validate_general_liability(payload))
    _execute_with_payload(engine, store, job_uuid, payload)
    with UnitOfWork(engine) as uow:
        service = _review_service(uow.session, store)
        original = service.get_review_for_job(job_uuid)
        assert {reason, "MISSING_GL_AGGREGATE", "UNEXPECTED_VEHICLE_SCHEDULE"} <= set(
            original.system_reason_codes
        )
        repaired_rows = service.get_review_for_job(
            job_uuid,
            submitted_collections=ReviewCollectionOverrides(
                vehicles=[],
                coverages=[
                    {"coverage_code": "GL_OCCURRENCE", "limits": {"per_occurrence": 1000000}},
                    {"coverage_code": "GL_AGGREGATE", "limits": {"aggregate": 2000000}},
                ],
            ),
            submitted_product_extensions={
                f"general_liability.{key}": value for key, value in edit.items()
            },
        )
        assert repaired_rows.system_reason_codes == ()
        assert repaired_rows.system_review_disposition == "PASS"


def test_save_review_rejects_missing_required_fields_before_db_write(tmp_path):
    engine = init_db(str(tmp_path / "required-save-fields.db"))
    store = InMemoryArtifactStore()

    # 1) Missing both policy_number and insured_name on document_type="unknown"
    job_both, _ = _seed_user_and_job(engine, store, idempotency_key="req-both")
    payload_both = _saveable_payload(policy_number="")
    payload_both["document_type"] = "unknown"
    payload_both["classification"] = {"policy_type": "commercial_auto", "document_type": "unknown"}
    payload_both["policy"].update(
        policy_number="",
        insured_name="",
        document_type="unknown",
    )
    _execute_with_payload(engine, store, job_both, payload_both)

    with UnitOfWork(engine) as uow:
        with pytest.raises(ApplicationValidationError) as exc_both:
            _save_review_for_job(uow.session, store, job_both, idempotency_key="save-both")
        assert exc_both.value.error_code == "validation.required_fields"
        assert {err.field for err in exc_both.value.field_errors} == {
            "policy_number",
            "insured_name",
        }
        assert uow.session.query(Policy).count() == 0

    # 2) Missing insured_name alone (previously raised uncaught UnsuccessfulProjectionError)
    job_insured, _ = _seed_user_and_job(engine, store, idempotency_key="req-insured")
    payload_insured = _saveable_payload(policy_number="CA-NO-INSURED")
    payload_insured["policy"]["insured_name"] = ""
    _execute_with_payload(engine, store, job_insured, payload_insured)

    with UnitOfWork(engine) as uow:
        with pytest.raises(ApplicationValidationError) as exc_insured:
            _save_review_for_job(uow.session, store, job_insured, idempotency_key="save-insured")
        assert exc_insured.value.error_code == "validation.required_fields"
        assert [err.field for err in exc_insured.value.field_errors] == ["insured_name"]
        assert uow.session.query(Policy).count() == 0

    # 3) Endorsement missing parent_policy_number
    job_end, _ = _seed_user_and_job(engine, store, idempotency_key="req-endorsement")
    payload_end = {
        "extractable": True,
        "document_type": "endorsement",
        "policy_data_source": "endorsement_summary",
        "classification": {"policy_type": "commercial_auto", "document_type": "endorsement"},
        "endorsement": {"parent_policy_number": "", "endorsement_type": "change"},
    }
    _execute_with_payload(engine, store, job_end, payload_end)

    with UnitOfWork(engine) as uow:
        with pytest.raises(ApplicationValidationError) as exc_end:
            _save_review_for_job(uow.session, store, job_end, idempotency_key="save-end")
        assert exc_end.value.error_code == "validation.required_fields"
        assert [err.field for err in exc_end.value.field_errors] == ["parent_policy_number"]


def test_confirmation_uses_canonical_values_and_schedule_order(tmp_path):
    engine = init_db(str(tmp_path / "canonical-confirm.db"))
    store = InMemoryArtifactStore()
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="canonical-confirm")
    payload = _saveable_payload()
    payload["coverages"] = []
    with UnitOfWork(engine) as uow:
        assert PolicyReviewService(uow.session).save_reviewed(payload, commit=False).success
        uow.commit()
    payload["policy"].update(
        naic_number="24260", business_name=None, effective_date="01/01/2026", premium="8450"
    )
    payload["drivers"] = [{"full_name": "Driver A"}, {"full_name": "Driver B"}]
    _execute_with_payload(engine, store, job_uuid, payload)
    with UnitOfWork(engine) as uow:
        service = _review_service(uow.session, store)
        token = service.get_review_for_job(job_uuid).reviewed_diff_token
        assert token

        def submitted_token(**kwargs):
            return service.build_review_with_submitted_values(
                job_uuid, **kwargs
            ).reviewed_diff_token

        assert (
            submitted_token(
                policy_overrides={
                    "naic_number": "24260",
                    "business_name": "",
                    "effective_date": "2026-01-01",
                },
                collection_overrides=ReviewCollectionOverrides(drivers=payload["drivers"][::-1]),
            )
            == token
        )
        assert submitted_token(policy_overrides={"naic_number": ""}) != token
        assert submitted_token(collection_overrides=ReviewCollectionOverrides(drivers=[])) != token
        assert submitted_token(selected_duplicate_action="create_new") != token
        # Existing interests are preserved on update and may change in another editor.
        policy = uow.session.query(Policy).one()
        policy.additional_interests.append(AdditionalInterest(name="Example Holder"))
        uow.session.flush()
        assert submitted_token() != token


def test_gl_edits_change_the_existing_update_preview_and_confirmation(tmp_path):
    engine = init_db(str(tmp_path / "gl-confirm.db"))
    store = InMemoryArtifactStore()
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="gl-confirm")
    payload = _saveable_payload()
    payload["classification"]["policy_type"] = "general_liability"
    payload["coverages"] = []
    payload["product_data"] = {"general_liability": {"coverage_trigger": "occurrence"}}
    with UnitOfWork(engine) as uow:
        assert PolicyReviewService(uow.session).save_reviewed(payload, commit=False).success
        uow.commit()
    payload["policy"]["premium"] = "8450"
    _execute_with_payload(engine, store, job_uuid, payload)
    with UnitOfWork(engine) as uow:
        service = _review_service(uow.session, store)
        original = service.get_review_for_job(job_uuid)
        edited = service.build_review_with_submitted_values(
            job_uuid,
            product_extension_overrides={"general_liability.coverage_trigger": "claims_made"},
        )
        assert (
            original.reviewed_diff_token
            and edited.reviewed_diff_token != original.reviewed_diff_token
        )
        trigger = next(
            row for row in edited.diff_rows if row.field == "general_liability.coverage_trigger"
        )
        assert (trigger.database_value, trigger.edited_value) == ("occurrence", "claims_made")
        classified = service.build_review_with_submitted_values(
            job_uuid,
            product_extension_overrides={
                "general_liability.classifications": [{"class_code": "12345"}]
            },
        )
        assert classified.reviewed_diff_token != original.reviewed_diff_token
        endorsed = service.build_review_with_submitted_values(
            job_uuid,
            product_extension_overrides={
                "general_liability.endorsements": {"waiver_of_subrogation": False}
            },
        )
        assert endorsed.reviewed_diff_token != original.reviewed_diff_token
        with_coverage = service.build_review_with_submitted_values(
            job_uuid,
            collection_overrides=ReviewCollectionOverrides(
                coverages=[
                    {"coverage_code": "GL_OCCURRENCE", "limits": {"per_occurrence": 1000000}}
                ]
            ),
        )
        assert with_coverage.reviewed_diff_token != original.reviewed_diff_token
