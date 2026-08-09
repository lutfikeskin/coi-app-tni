"""M06b save-time Path B document-core persistence tests."""

from __future__ import annotations

import hashlib
from datetime import date, datetime
from io import BytesIO
from types import SimpleNamespace

import pytest
from pypdf import PdfWriter

import core.application.document_core_persistence as document_core_persistence_module
from core.application.artifact_storage import InMemoryArtifactStore
from core.application.candidate_persistence import (
    COMPONENT_TYPE_FIELD_EXTRACTOR,
)
from core.application.document_core_persistence import (
    COMPONENT_TYPE_DOCUMENT_PROCESSOR,
    DocumentCorePersistenceOutcome,
    persist_document_core,
)
from core.application.extraction_jobs import ExtractionJobExecutor, ExtractionJobService
from core.application.job_operations import JobOperationsService
from core.application.malware_scan import AllowAllMalwareScanner
from core.audit import AuditActor
from core.database import (
    AppUser,
    AppEvent,
    Document,
    DocumentPage,
    DocumentRegion,
    ExtractionCandidate,
    ExtractionCandidateEvidence,
    ExtractionRun,
    PipelineComponentRun,
    Policy,
    init_db,
)
from core.document_intelligence_contracts import (
    DocumentPage as ContractPage,
    DocumentRegion as ContractRegion,
    DocumentRepresentation,
    PageTextQuality,
    ProcessorIdentity,
    SourceDocument,
    SourceDocumentInput,
)
from core.platform.config import (
    RuntimeSettings,
    resolve_document_core_persistence_mode,
)
from core.platform.runtime import AppRuntime
from core.platform.streamlit_adapter import runtime_settings_from_streamlit
from core.platform.unit_of_work import UnitOfWork
from modules.extraction.document_core_processor import (
    CONFIGURATION_FINGERPRINT,
    process_document_core,
)


def _policy(**kwargs) -> Policy:
    defaults = {
        "insured_name": "Ada",
        "carrier_name": "Example",
        "effective_date": date(2024, 1, 1),
        "expiration_date": date(2025, 1, 1),
        "status": "Active",
    }
    defaults.update(kwargs)
    return Policy(**defaults)


def _minimal_pdf() -> bytes:
    buffer = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.write(buffer)
    return buffer.getvalue()


def _pdf_with_text(text: str = "Policy Number ABC-123") -> bytes:
    import fitz

    document = fitz.open()
    page = document.new_page(width=200, height=200)
    page.insert_text((20, 40), text)
    content = document.tobytes()
    document.close()
    return content


def _actor() -> AuditActor:
    return AuditActor(user_id=1, email="op@example.com", role="user")


class _DeterministicClock:
    def __init__(self) -> None:
        self.value = 0.0

    def __call__(self) -> float:
        return self.value

    def advance(self, milliseconds: int) -> None:
        self.value += milliseconds / 1000


class _FixedUtcNow:
    values: list[datetime] = []

    @classmethod
    def utcnow(cls) -> datetime:
        return cls.values.pop(0)


def _saveable_payload(*, policy_number: str = "POL-CORE-1") -> dict:
    return {
        "document_type": "policy",
        "classification": {
            "policy_type": "commercial_auto",
            "document_type": "policy_declaration",
        },
        "policy": {
            "insured_name": "Ada Lovelace",
            "business_name": "Analytical Engines LLC",
            "policy_number": policy_number,
            "carrier_name": "Example Mutual",
            "effective_date": "2024-01-01",
            "expiration_date": "2025-01-01",
            "status": "Active",
        },
        "coverages": [],
        "vehicles": [],
        "drivers": [],
    }


def _seed_user_and_job(engine, store, *, idempotency_key: str, pdf: bytes | None = None):
    content = pdf if pdf is not None else _minimal_pdf()
    sha = hashlib.sha256(content).hexdigest()
    with UnitOfWork(engine) as uow:
        user = uow.session.query(AppUser).filter_by(email="op@example.com").one_or_none()
        if user is None:
            user = AppUser(email="op@example.com", role="user", status="approved")
            uow.session.add(user)
            uow.session.flush()
        actor = AuditActor(user_id=int(user.id), email=user.email, role=user.role)
        created = ExtractionJobService(uow.session, store, actor=actor).create_process_pdf_job(
            content=content,
            filename="policy.pdf",
            content_type="application/pdf",
            sha256=sha,
            idempotency_key=idempotency_key,
        )
        uow.commit()
        return str(created.snapshot.job_id), sha, content


def _execute_with_payload(engine, store, job_uuid: str, payload: dict, *, pdf: bytes) -> None:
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


def _representation_from_pdf(pdf: bytes) -> DocumentRepresentation:
    sha = hashlib.sha256(pdf).hexdigest()
    return process_document_core(
        SourceDocumentInput(source=SourceDocument(sha256=sha), content=pdf)
    )


def _synthetic_representation(*, pages: int = 1, regions_per_page: int = 0) -> DocumentRepresentation:
    page_rows = []
    for page_number in range(1, pages + 1):
        regions = tuple(
            ContractRegion(
                page_number=page_number,
                kind="word",
                bounds=(0.1, 0.1, 0.2, 0.2),
                text=None,
                reading_order=index,
            )
            for index in range(regions_per_page)
        )
        page_rows.append(
            ContractPage(
                number=page_number,
                width=100.0,
                height=200.0,
                regions=regions,
                native_text="",
                text_quality=PageTextQuality(
                    native_character_count=0,
                    word_count=regions_per_page,
                    block_count=0,
                    text_poor=regions_per_page < 5,
                ),
            )
        )
    return DocumentRepresentation(
        source=SourceDocument(sha256="a" * 64),
        pages=tuple(page_rows),
        processor=ProcessorIdentity("pymupdf", "1.0.0", CONFIGURATION_FINGERPRINT),
    )


def test_document_core_persistence_mode_resolver_and_threading(mock_db_session, monkeypatch):
    assert RuntimeSettings.from_env({}).document_core_persistence_mode == "disabled"
    assert (
        RuntimeSettings.from_env({"DOCUMENT_CORE_PERSISTENCE_MODE": " SHADOW "})
        .document_core_persistence_mode
        == "shadow"
    )
    with pytest.raises(ValueError, match="DOCUMENT_CORE_PERSISTENCE_MODE"):
        resolve_document_core_persistence_mode({"DOCUMENT_CORE_PERSISTENCE_MODE": "enabled"})

    monkeypatch.delenv("DOCUMENT_CORE_PERSISTENCE_MODE", raising=False)
    fake_st = SimpleNamespace(
        session_state={"DOCUMENT_CORE_PERSISTENCE_MODE": "shadow"},
        secrets={"DOCUMENT_CORE_PERSISTENCE_MODE": "disabled"},
    )
    assert runtime_settings_from_streamlit(fake_st).document_core_persistence_mode == "disabled"
    fake_st.secrets["DOCUMENT_CORE_PERSISTENCE_MODE"] = "shadow"
    assert runtime_settings_from_streamlit(fake_st).document_core_persistence_mode == "shadow"

    runtime = AppRuntime(
        engine=mock_db_session.get_bind(),
        settings=RuntimeSettings(document_core_persistence_mode="shadow"),
    )
    service = runtime.extraction_jobs(mock_db_session)
    assert service.document_core_persistence_mode == "shadow"


def test_persist_document_core_success_and_geometry_only(tmp_path):
    engine = init_db(str(tmp_path / "core-persist-success.db"))
    pdf = _pdf_with_text()
    representation = _representation_from_pdf(pdf)
    assert len(representation.pages) >= 1
    assert sum(len(page.regions) for page in representation.pages) >= 1

    with UnitOfWork(engine) as uow:
        policy = _policy(policy_number="POL-GEO-1")
        uow.session.add(policy)
        uow.session.flush()
        document = Document(
            tenant_id=1,
            sha256=hashlib.sha256(pdf).hexdigest(),
            document_type="policy_declaration",
            source_channel="extraction",
            parse_status="extracted",
            review_status="completed",
            policy_id=policy.id,
        )
        uow.session.add(document)
        uow.session.flush()
        run = ExtractionRun(
            tenant_id=1,
            correlation_id="core-persist-success",
            document_sha256=document.sha256,
            status="succeeded",
            document_id=document.id,
            policy_id=policy.id,
            started_at=datetime.utcnow(),
            completed_at=datetime.utcnow(),
        )
        uow.session.add(run)
        uow.session.flush()

        outcome = persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.reason_code is None
    assert outcome.component_run_id is not None
    assert outcome.page_count == len(representation.pages)
    assert outcome.region_count >= 1

    with UnitOfWork(engine) as uow:
        runs = uow.session.query(PipelineComponentRun).all()
        assert len(runs) == 1
        assert runs[0].component_type == COMPONENT_TYPE_DOCUMENT_PROCESSOR
        assert runs[0].id == outcome.component_run_id
        assert runs[0].duration_ms is not None
        assert runs[0].tenant_id == 1
        assert runs[0].config_fingerprint == CONFIGURATION_FINGERPRINT
        pages = uow.session.query(DocumentPage).all()
        assert len(pages) == outcome.page_count
        assert all(page.artifact_reference is None for page in pages)
        regions = uow.session.query(DocumentRegion).all()
        assert len(regions) == outcome.region_count
        assert all(region.confidence is None for region in regions)
        assert all(region.tenant_id == 1 for region in regions)
        # Geometry-only: ORM has no text columns; assert no accidental text attrs.
        for region in regions:
            assert not hasattr(region, "text")
            assert 0.0 <= region.bbox_left <= region.bbox_right <= 1.0
            assert 0.0 <= region.bbox_top <= region.bbox_bottom <= 1.0


def test_document_core_duration_covers_append_through_final_flush(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "core-persist-timing.db"))
    representation = _synthetic_representation(pages=1, regions_per_page=1)
    started_at = datetime(2024, 1, 1, 12, 0, 0)
    completed_at = datetime(2024, 1, 1, 12, 0, 1)

    with UnitOfWork(engine) as uow:
        policy = _policy(policy_number="POL-TIMING-CORE")
        uow.session.add(policy)
        uow.session.flush()
        document = Document(
            tenant_id=1,
            sha256="t" * 64,
            document_type="policy_declaration",
            source_channel="extraction",
            parse_status="extracted",
            review_status="completed",
            policy_id=policy.id,
        )
        uow.session.add(document)
        uow.session.flush()
        run = ExtractionRun(
            tenant_id=1,
            correlation_id="core-persist-timing",
            document_sha256=document.sha256,
            status="succeeded",
            document_id=document.id,
            policy_id=policy.id,
            started_at=datetime.utcnow(),
        )
        uow.session.add(run)
        uow.session.flush()

        clock = _DeterministicClock()
        _FixedUtcNow.values = [started_at, completed_at]
        monkeypatch.setattr(
            document_core_persistence_module,
            "time",
            SimpleNamespace(perf_counter=clock),
        )
        monkeypatch.setattr(document_core_persistence_module, "datetime", _FixedUtcNow)
        original_flush = uow.session.flush

        def tracked_flush(*args, **kwargs):
            had_work = bool(uow.session.new or uow.session.dirty or uow.session.deleted)
            includes_final_geometry = any(
                isinstance(row, DocumentRegion) for row in uow.session.new
            )
            result = original_flush(*args, **kwargs)
            if had_work:
                clock.advance(100 if includes_final_geometry else 1)
            return result

        monkeypatch.setattr(uow.session, "flush", tracked_flush)
        outcome = persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.duration_ms is not None
    assert outcome.duration_ms >= 100
    with UnitOfWork(engine) as uow:
        component_run = uow.session.query(PipelineComponentRun).one()
        assert component_run.duration_ms is not None
        assert component_run.duration_ms >= 100
        assert component_run.duration_ms <= outcome.duration_ms
        assert component_run.started_at == started_at
        assert component_run.completed_at == completed_at
        assert component_run.completed_at > component_run.started_at


def test_persist_document_core_empty_regions(tmp_path):
    engine = init_db(str(tmp_path / "core-persist-empty.db"))
    representation = _synthetic_representation(pages=1, regions_per_page=0)

    with UnitOfWork(engine) as uow:
        policy = _policy(policy_number="POL-EMPTY-1")
        uow.session.add(policy)
        uow.session.flush()
        document = Document(
            tenant_id=1,
            sha256="b" * 64,
            document_type="policy_declaration",
            source_channel="extraction",
            parse_status="extracted",
            review_status="completed",
            policy_id=policy.id,
        )
        uow.session.add(document)
        uow.session.flush()
        run = ExtractionRun(
            tenant_id=1,
            correlation_id="core-persist-empty",
            document_sha256=document.sha256,
            status="succeeded",
            document_id=document.id,
            policy_id=policy.id,
            started_at=datetime.utcnow(),
        )
        uow.session.add(run)
        uow.session.flush()
        outcome = persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.page_count == 1
    assert outcome.region_count == 0
    with UnitOfWork(engine) as uow:
        assert uow.session.query(DocumentPage).count() == 1
        assert uow.session.query(DocumentRegion).count() == 0


def test_persist_document_core_two_runs_coexist(tmp_path):
    """Two persist_document_core calls append coexisting processor runs/pages/regions."""
    engine = init_db(str(tmp_path / "core-persist-coexist.db"))
    first = _synthetic_representation(pages=1, regions_per_page=2)
    second = _synthetic_representation(pages=1, regions_per_page=3)

    with UnitOfWork(engine) as uow:
        policy = _policy(policy_number="POL-COEXIST-1")
        uow.session.add(policy)
        uow.session.flush()
        document = Document(
            tenant_id=1,
            sha256="c" * 64,
            document_type="policy_declaration",
            source_channel="extraction",
            parse_status="extracted",
            review_status="completed",
            policy_id=policy.id,
        )
        uow.session.add(document)
        uow.session.flush()
        run = ExtractionRun(
            tenant_id=1,
            correlation_id="core-persist-coexist",
            document_sha256=document.sha256,
            status="succeeded",
            document_id=document.id,
            policy_id=policy.id,
            started_at=datetime.utcnow(),
        )
        uow.session.add(run)
        uow.session.flush()
        first_outcome = persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        second_outcome = persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        uow.commit()

    assert first_outcome.status == "persisted"
    assert second_outcome.status == "persisted"
    assert second_outcome.region_count == 3
    with UnitOfWork(engine) as uow:
        processor_runs = (
            uow.session.query(PipelineComponentRun)
            .filter_by(component_type=COMPONENT_TYPE_DOCUMENT_PROCESSOR)
            .order_by(PipelineComponentRun.id.asc())
            .all()
        )
        assert len(processor_runs) == 2
        pages = uow.session.query(DocumentPage).all()
        assert len(pages) == 2
        assert {int(p.component_run_id) for p in pages} == {
            int(processor_runs[0].id),
            int(processor_runs[1].id),
        }
        assert uow.session.query(DocumentRegion).count() == 5  # 2 + 3


def test_persist_document_core_preserves_preexisting_evidence(tmp_path):
    """Second document-core persist leaves prior candidates/evidence intact."""
    engine = init_db(str(tmp_path / "core-persist-evidence-preserve.db"))
    first = _synthetic_representation(pages=1, regions_per_page=2)
    second = _synthetic_representation(pages=1, regions_per_page=4)

    with UnitOfWork(engine) as uow:
        policy = _policy(policy_number="POL-EVID-PRESERVE")
        uow.session.add(policy)
        uow.session.flush()
        document = Document(
            tenant_id=1,
            sha256="e" * 64,
            document_type="policy_declaration",
            source_channel="extraction",
            parse_status="extracted",
            review_status="completed",
            policy_id=policy.id,
        )
        uow.session.add(document)
        uow.session.flush()
        run = ExtractionRun(
            tenant_id=1,
            correlation_id="core-evidence-preserve",
            document_sha256=document.sha256,
            status="succeeded",
            document_id=document.id,
            policy_id=policy.id,
            started_at=datetime.utcnow(),
        )
        uow.session.add(run)
        uow.session.flush()

        first_outcome = persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        assert first_outcome.status == "persisted"

        extractor_run = PipelineComponentRun(
            tenant_id=1,
            document_id=int(document.id),
            extraction_run_id=int(run.id),
            component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
            implementation_name="policy_number_label_extractor",
            implementation_version="1.0.0",
            status="succeeded",
            attempt_number=1,
            started_at=datetime.utcnow(),
            completed_at=datetime.utcnow(),
        )
        uow.session.add(extractor_run)
        uow.session.flush()
        region = uow.session.query(DocumentRegion).first()
        assert region is not None
        prior_region_id = int(region.id)
        candidate = ExtractionCandidate(
            tenant_id=1,
            document_id=int(document.id),
            component_run_id=int(extractor_run.id),
            field_name="policy.policy_number",
            raw_value="ABC-12345",
            normalized_value="ABC-12345",
            validation_status="valid",
            validation_reason_code="plausible_format",
        )
        uow.session.add(candidate)
        uow.session.flush()
        uow.session.add(
            ExtractionCandidateEvidence(
                tenant_id=1,
                document_id=int(document.id),
                candidate_id=int(candidate.id),
                region_id=prior_region_id,
                page_number=1,
            )
        )
        uow.session.flush()

        append = persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        uow.commit()

    assert append.status == "persisted"
    assert append.region_count == 4
    with UnitOfWork(engine) as uow:
        assert uow.session.query(ExtractionCandidateEvidence).count() == 1
        assert uow.session.query(ExtractionCandidate).count() == 1
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(component_type=COMPONENT_TYPE_FIELD_EXTRACTOR)
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(component_type=COMPONENT_TYPE_DOCUMENT_PROCESSOR)
            .count()
            == 2
        )
        assert uow.session.query(DocumentRegion).count() == 6  # 2 + 4
        evidence = uow.session.query(ExtractionCandidateEvidence).one()
        assert int(evidence.region_id) == prior_region_id


def test_persist_document_core_tenant_mismatch(tmp_path):
    engine = init_db(str(tmp_path / "core-persist-tenant.db"))
    representation = _synthetic_representation(pages=1, regions_per_page=1)

    with UnitOfWork(engine) as uow:
        policy = _policy(policy_number="POL-TENANT-1")
        uow.session.add(policy)
        uow.session.flush()
        document = Document(
            tenant_id=1,
            sha256="d" * 64,
            document_type="policy_declaration",
            source_channel="extraction",
            parse_status="extracted",
            review_status="completed",
            policy_id=policy.id,
        )
        uow.session.add(document)
        uow.session.flush()
        run = ExtractionRun(
            tenant_id=2,
            correlation_id="core-persist-tenant",
            document_sha256=document.sha256,
            status="succeeded",
            document_id=document.id,
            policy_id=policy.id,
            started_at=datetime.utcnow(),
        )
        uow.session.add(run)
        uow.session.flush()
        outcome = persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "failed"
    assert outcome.reason_code == "tenant_mismatch"
    assert outcome.component_run_id is None
    with UnitOfWork(engine) as uow:
        assert uow.session.query(PipelineComponentRun).count() == 0
        assert uow.session.query(DocumentPage).count() == 0
        assert uow.session.query(DocumentRegion).count() == 0


def test_shadow_save_persists_document_core_rows(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "core-shadow-save.db"))
    store = InMemoryArtifactStore()
    pdf = _pdf_with_text()
    job_uuid, _sha, _content = _seed_user_and_job(
        engine, store, idempotency_key="core-shadow-1", pdf=pdf
    )
    _execute_with_payload(
        engine, store, job_uuid, _saveable_payload(policy_number="POL-SHADOW-1"), pdf=pdf
    )

    events: list[dict] = []

    def capture_event(event_name, **kwargs):
        if event_name == "document_core_persistence_observed":
            events.append({"event": event_name, **kwargs})
        return {"event": event_name}

    monkeypatch.setattr("core.application.extraction_jobs.log_event", capture_event)

    with UnitOfWork(engine) as uow:
        service = ExtractionJobService(
            uow.session,
            store,
            actor=_actor(),
            document_core_persistence_mode="shadow",
        )
        result = service.save_review_for_job(job_uuid, idempotency_key="core-shadow-save-1")
        uow.commit()

    assert result.success is True
    assert result.disposition == "saved"
    assert result.policy_id is not None

    with UnitOfWork(engine) as uow:
        runs = uow.session.query(PipelineComponentRun).all()
        assert len(runs) == 1
        assert uow.session.query(DocumentPage).count() >= 1
        assert uow.session.query(DocumentRegion).count() >= 1
        component_run_id = int(runs[0].id)
        assert runs[0].duration_ms is not None
        policy = uow.session.get(Policy, int(result.policy_id))
        assert policy is not None
        assert policy.policy_number == "POL-SHADOW-1"

    assert events
    assert events[0]["status"] == "persisted"
    assert events[0]["metadata"]["reason_code"] is None
    assert events[0]["metadata"]["component_run_id"] == component_run_id
    with UnitOfWork(engine) as uow:
        app_event = uow.session.query(AppEvent).filter_by(
            event_name="document_core_persistence_observed"
        ).one()
        assert app_event.status == "persisted"
        assert app_event.metadata_json["component_run_id"] == component_run_id


def test_persistence_observation_uses_caller_owned_transaction(tmp_path):
    engine = init_db(str(tmp_path / "core-telemetry-transaction.db"))
    store = InMemoryArtifactStore()
    pdf = _pdf_with_text()
    job_uuid, _sha, _content = _seed_user_and_job(
        engine, store, idempotency_key="core-telemetry-transaction-1", pdf=pdf
    )
    _execute_with_payload(
        engine,
        store,
        job_uuid,
        _saveable_payload(policy_number="POL-TELEMETRY-TRANSACTION"),
        pdf=pdf,
    )

    with UnitOfWork(engine) as uow:
        result = ExtractionJobService(
            uow.session,
            store,
            actor=_actor(),
            document_core_persistence_mode="shadow",
        ).save_review_for_job(
            job_uuid,
            idempotency_key="core-telemetry-transaction-save",
        )
        assert result.success is True
        assert (
            uow.session.query(AppEvent)
            .filter_by(event_name="document_core_persistence_observed")
            .count()
            == 1
        )
        uow.rollback()

    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(AppEvent)
            .filter_by(event_name="document_core_persistence_observed")
            .count()
            == 0
        )


def test_flag_disabled_skips_artifact_and_rows(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "core-disabled.db"))
    store = InMemoryArtifactStore()
    pdf = _minimal_pdf()
    job_uuid, _sha, _content = _seed_user_and_job(
        engine, store, idempotency_key="core-disabled-1", pdf=pdf
    )
    _execute_with_payload(
        engine, store, job_uuid, _saveable_payload(policy_number="POL-DISABLED-1"), pdf=pdf
    )

    parse_calls = {"count": 0}

    def counting_parse(*_args, **_kwargs):
        parse_calls["count"] += 1
        raise AssertionError("process_document_core must not run when persistence is disabled")

    monkeypatch.setattr(
        "core.application.extraction_jobs.process_document_core",
        counting_parse,
    )
    telemetry_events: list[str] = []
    monkeypatch.setattr(
        "core.application.extraction_jobs.log_event",
        lambda event_name, **_kwargs: telemetry_events.append(event_name),
    )

    with UnitOfWork(engine) as uow:
        service = ExtractionJobService(
            uow.session,
            store,
            actor=_actor(),
            document_core_persistence_mode="disabled",
        )
        prepare_calls = {"count": 0}
        original_prepare = service._prepare_document_core_representation

        def tracked_prepare(job, reviewed):
            prepare_calls["count"] += 1
            outcome = original_prepare(job, reviewed)
            assert outcome == (None, None, None)
            return outcome

        monkeypatch.setattr(service, "_prepare_document_core_representation", tracked_prepare)
        result = service.save_review_for_job(job_uuid, idempotency_key="core-disabled-save-1")
        uow.commit()

    assert result.success is True
    assert result.disposition == "saved"
    assert prepare_calls["count"] == 1
    assert parse_calls["count"] == 0
    assert "document_core_persistence_observed" not in telemetry_events
    with UnitOfWork(engine) as uow:
        assert uow.session.query(PipelineComponentRun).count() == 0
        assert uow.session.query(DocumentPage).count() == 0
        assert uow.session.query(DocumentRegion).count() == 0


def test_artifact_unavailable_leaves_save_untouched(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "core-artifact-missing.db"))
    store = InMemoryArtifactStore()
    pdf = _minimal_pdf()
    job_uuid, _sha, _content = _seed_user_and_job(
        engine, store, idempotency_key="core-missing-1", pdf=pdf
    )
    _execute_with_payload(
        engine, store, job_uuid, _saveable_payload(policy_number="POL-MISSING-1"), pdf=pdf
    )

    outcomes: list[DocumentCorePersistenceOutcome] = []

    with UnitOfWork(engine) as uow:
        service = ExtractionJobService(
            uow.session,
            store,
            actor=_actor(),
            document_core_persistence_mode="shadow",
        )
        monkeypatch.setattr(
            service.operations,
            "source_artifact_for_job",
            lambda _job: None,
        )
        original_emit = service._emit_document_core_persistence_telemetry

        def capture(outcome, representation):
            outcomes.append(outcome)
            return original_emit(outcome, representation)

        service._emit_document_core_persistence_telemetry = capture  # type: ignore[method-assign]
        result = service.save_review_for_job(job_uuid, idempotency_key="core-missing-save-1")
        uow.commit()

    assert result.success is True
    assert result.disposition == "saved"
    assert outcomes
    assert outcomes[0].status == "skipped"
    assert outcomes[0].reason_code == "artifact_unavailable"
    assert outcomes[0].component_run_id is None
    with UnitOfWork(engine) as uow:
        assert uow.session.query(PipelineComponentRun).count() == 0
        assert uow.session.get(Policy, int(result.policy_id)) is not None


def test_sha256_mismatch_skips_rows(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "core-sha-mismatch.db"))
    store = InMemoryArtifactStore()
    pdf = _minimal_pdf()
    job_uuid, _sha, _content = _seed_user_and_job(
        engine, store, idempotency_key="core-sha-1", pdf=pdf
    )
    _execute_with_payload(
        engine, store, job_uuid, _saveable_payload(policy_number="POL-SHA-1"), pdf=pdf
    )

    outcomes: list[DocumentCorePersistenceOutcome] = []
    with UnitOfWork(engine) as uow:
        service = ExtractionJobService(
            uow.session,
            store,
            actor=_actor(),
            document_core_persistence_mode="shadow",
        )
        source = JobOperationsService(uow.session).source_artifact_for_job(
            JobOperationsService(uow.session).get(job_uuid)
        )
        assert source is not None
        fake_source = SimpleNamespace(
            storage_key=source.storage_key,
            sha256="f" * 64,
        )
        monkeypatch.setattr(
            service.operations,
            "source_artifact_for_job",
            lambda _job: fake_source,
        )

        def capture(outcome, representation):
            outcomes.append(outcome)

        service._emit_document_core_persistence_telemetry = capture  # type: ignore[method-assign]
        result = service.save_review_for_job(job_uuid, idempotency_key="core-sha-save-1")
        uow.commit()

    assert result.success is True
    assert result.disposition == "saved"
    assert outcomes[0].status == "skipped"
    assert outcomes[0].reason_code == "sha256_mismatch"
    assert outcomes[0].component_run_id is None
    with UnitOfWork(engine) as uow:
        assert uow.session.query(PipelineComponentRun).count() == 0


def test_parse_failure_leaves_save_untouched(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "core-parse-fail.db"))
    store = InMemoryArtifactStore()
    pdf = _minimal_pdf()
    job_uuid, _sha, _content = _seed_user_and_job(
        engine, store, idempotency_key="core-parse-1", pdf=pdf
    )
    _execute_with_payload(
        engine, store, job_uuid, _saveable_payload(policy_number="POL-PARSE-1"), pdf=pdf
    )

    outcomes: list[DocumentCorePersistenceOutcome] = []
    with UnitOfWork(engine) as uow:
        service = ExtractionJobService(
            uow.session,
            store,
            actor=_actor(),
            document_core_persistence_mode="shadow",
        )
        monkeypatch.setattr(
            "core.application.extraction_jobs.process_document_core",
            lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("boom")),
        )

        def capture(outcome, representation):
            outcomes.append(outcome)

        service._emit_document_core_persistence_telemetry = capture  # type: ignore[method-assign]
        result = service.save_review_for_job(job_uuid, idempotency_key="core-parse-save-1")
        uow.commit()

    assert result.success is True
    assert result.disposition == "saved"
    assert outcomes[0].status == "failed"
    assert outcomes[0].reason_code == "parse_failed"
    assert outcomes[0].component_run_id is None
    with UnitOfWork(engine) as uow:
        assert uow.session.query(PipelineComponentRun).count() == 0
        assert uow.session.query(Policy).filter_by(policy_number="POL-PARSE-1").count() == 1


def test_baseline_save_result_unchanged_flag_on_vs_off(tmp_path):
    engine = init_db(str(tmp_path / "core-baseline.db"))
    store = InMemoryArtifactStore()
    pdf = _minimal_pdf()

    job_off, _sha, _ = _seed_user_and_job(
        engine, store, idempotency_key="core-base-off", pdf=pdf
    )
    _execute_with_payload(
        engine, store, job_off, _saveable_payload(policy_number="POL-BASE-OFF"), pdf=pdf
    )
    with UnitOfWork(engine) as uow:
        off = ExtractionJobService(
            uow.session,
            store,
            actor=_actor(),
            document_core_persistence_mode="disabled",
        ).save_review_for_job(job_off, idempotency_key="core-base-off-save")
        uow.commit()

    job_on, _sha2, _ = _seed_user_and_job(
        engine, store, idempotency_key="core-base-on", pdf=pdf
    )
    _execute_with_payload(
        engine, store, job_on, _saveable_payload(policy_number="POL-BASE-ON"), pdf=pdf
    )
    with UnitOfWork(engine) as uow:
        on = ExtractionJobService(
            uow.session,
            store,
            actor=_actor(),
            document_core_persistence_mode="shadow",
        ).save_review_for_job(job_on, idempotency_key="core-base-on-save")
        uow.commit()

    assert off.success is True and on.success is True
    assert off.disposition == on.disposition == "saved"
    assert off.created is True and on.created is True
    assert "Saved" in (off.message or "") or off.message
    assert "Saved" in (on.message or "") or on.message
    assert off.policy_id is not None and on.policy_id is not None


def test_telemetry_allowlist_excludes_text_and_filenames():
    outcome = DocumentCorePersistenceOutcome(
        status="persisted",
        reason_code=None,
        component_run_id=42,
        page_count=1,
        region_count=2,
        duration_ms=12,
    )
    representation = _synthetic_representation(pages=1, regions_per_page=1)
    captured: dict = {}

    def fake_log_event(event_name, **kwargs):
        captured["event"] = event_name
        captured.update(kwargs)
        return {"event": event_name}

    original = ExtractionJobService._emit_document_core_persistence_telemetry
    # Bind through a temporary patch of log_event used by the static method.
    import core.application.extraction_jobs as extraction_jobs

    previous = extraction_jobs.log_event
    extraction_jobs.log_event = fake_log_event
    try:
        ExtractionJobService._emit_document_core_persistence_telemetry(
            outcome, representation
        )
    finally:
        extraction_jobs.log_event = previous

    assert captured["event"] == "document_core_persistence_observed"
    metadata = captured["metadata"]
    forbidden = {
        "text",
        "filename",
        "native_text",
        "content",
        "policy_number",
        "sha256",
        "document_sha256",
        "snippet",
    }
    assert forbidden.isdisjoint(metadata.keys())
    assert metadata["stage"] == "document_core_persistence"
    assert metadata["page_count"] == 1
    assert metadata["region_count"] == 2
    assert metadata["component_run_id"] == 42
    assert "configuration_fingerprint" in metadata
    _ = original
