"""M06c/M07b/M07d/M07f/M07h/M07j/M07l/M07n/M07p save-time candidate and evidence persistence tests."""

from __future__ import annotations

import hashlib
from datetime import date, datetime
from io import BytesIO
from types import SimpleNamespace

import pytest
from pypdf import PdfWriter

import core.application.candidate_persistence as candidate_persistence_module
from core.application.artifact_storage import InMemoryArtifactStore
from core.application.candidate_persistence import (
    COMPONENT_TYPE_FIELD_EXTRACTOR,
    CandidatePersistenceOutcome,
    _build_word_region_index,
    persist_carrier_name_candidates,
    persist_effective_date_candidates,
    persist_expiration_date_candidates,
    persist_form_number_candidates,
    persist_insured_name_candidates,
    persist_naic_number_candidates,
    persist_policy_number_candidates,
    persist_underwriter_name_candidates,
    persist_vin_candidates,
)
from core.application.document_core_persistence import (
    COMPONENT_TYPE_DOCUMENT_PROCESSOR,
    persist_document_core,
)
from core.application.extraction_jobs import ExtractionJobExecutor, ExtractionJobService
from core.application.malware_scan import AllowAllMalwareScanner
from core.audit import AuditActor
from core.database import (
    AppUser,
    AppEvent,
    Document,
    DocumentPage,
    DocumentRegion,
    ExtractedField,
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
    FieldCandidate,
    PageTextQuality,
    ProcessorIdentity,
    SourceDocument,
)
from core.platform.config import (
    RuntimeSettings,
    resolve_candidate_persistence_mode,
)
from core.platform.runtime import AppRuntime
from core.platform.streamlit_adapter import runtime_settings_from_streamlit
from core.platform.unit_of_work import UnitOfWork
from modules.extraction.document_core_processor import CONFIGURATION_FINGERPRINT
from modules.extraction.effective_date_candidates import (
    CONFIGURATION_FINGERPRINT as EFFECTIVE_DATE_CONFIGURATION_FINGERPRINT,
    EFFECTIVE_DATE_EXTRACTOR_NAME,
    EFFECTIVE_DATE_EXTRACTOR_VERSION,
    EFFECTIVE_DATE_FIELD,
)
from modules.extraction.expiration_date_candidates import (
    CONFIGURATION_FINGERPRINT as EXPIRATION_DATE_CONFIGURATION_FINGERPRINT,
    EXPIRATION_DATE_EXTRACTOR_NAME,
    EXPIRATION_DATE_EXTRACTOR_VERSION,
    EXPIRATION_DATE_FIELD,
)
from modules.extraction.carrier_name_candidates import (
    CONFIGURATION_FINGERPRINT as CARRIER_NAME_CONFIGURATION_FINGERPRINT,
    CARRIER_NAME_EXTRACTOR_NAME,
    CARRIER_NAME_EXTRACTOR_VERSION,
    CARRIER_NAME_FIELD,
)
from modules.extraction.insured_name_candidates import (
    CONFIGURATION_FINGERPRINT as INSURED_NAME_CONFIGURATION_FINGERPRINT,
    INSURED_NAME_EXTRACTOR_NAME,
    INSURED_NAME_EXTRACTOR_VERSION,
    INSURED_NAME_FIELD,
)
from modules.extraction.policy_number_candidates import (
    CONFIGURATION_FINGERPRINT as POLICY_NUMBER_CONFIGURATION_FINGERPRINT,
    POLICY_NUMBER_EXTRACTOR_NAME,
    POLICY_NUMBER_EXTRACTOR_VERSION,
    POLICY_NUMBER_FIELD,
)
from modules.extraction.underwriter_name_candidates import (
    CONFIGURATION_FINGERPRINT as UNDERWRITER_NAME_CONFIGURATION_FINGERPRINT,
    UNDERWRITER_NAME_EXTRACTOR_NAME,
    UNDERWRITER_NAME_EXTRACTOR_VERSION,
    UNDERWRITER_NAME_FIELD,
)
from modules.extraction.naic_number_candidates import (
    CONFIGURATION_FINGERPRINT as NAIC_NUMBER_CONFIGURATION_FINGERPRINT,
    NAIC_NUMBER_EXTRACTOR_NAME,
    NAIC_NUMBER_EXTRACTOR_VERSION,
    NAIC_NUMBER_FIELD,
)
from modules.extraction.form_number_candidates import (
    CONFIGURATION_FINGERPRINT as FORM_NUMBER_CONFIGURATION_FINGERPRINT,
    FORM_NUMBER_EXTRACTOR_NAME,
    FORM_NUMBER_EXTRACTOR_VERSION,
    FORM_NUMBER_FIELD,
)
from modules.extraction.vin_candidates import (
    CONFIGURATION_FINGERPRINT as VIN_CONFIGURATION_FINGERPRINT,
    VIN_EXTRACTOR_NAME,
    VIN_EXTRACTOR_VERSION,
    VIN_FIELD,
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


def _pdf_with_text(text: str = "Policy Number ABC-12345") -> bytes:
    import fitz

    document = fitz.open()
    page = document.new_page(width=200, height=200)
    page.insert_text((20, 40), text)
    content = document.tobytes()
    document.close()
    return content


def _pdf_with_policy_and_effective_date() -> bytes:
    """Wide enough that both label+value phrases survive native word extraction."""
    import fitz

    document = fitz.open()
    page = document.new_page(width=400, height=200)
    page.insert_text((20, 40), "Policy Number ABC-12345")
    page.insert_text((20, 68), "Effective Date 01/15/2024")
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


def _saveable_payload(*, policy_number: str = "POL-CAND-1") -> dict:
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


def _word_page(*words: str) -> ContractPage:
    regions = tuple(
        ContractRegion(
            page_number=1,
            kind="word",
            bounds=(0.1, 0.1 + index * 0.05, 0.4, 0.15 + index * 0.05),
            text=word,
            reading_order=index,
        )
        for index, word in enumerate(words)
    )
    return ContractPage(
        number=1,
        width=100.0,
        height=200.0,
        regions=regions,
        native_text=" ".join(words),
        text_quality=PageTextQuality(
            native_character_count=sum(len(word) for word in words),
            word_count=len(words),
            block_count=0,
            text_poor=False,
        ),
    )


def _representation_with_words(*words: str) -> DocumentRepresentation:
    return DocumentRepresentation(
        source=SourceDocument(sha256="a" * 64),
        pages=(_word_page(*words),),
        processor=ProcessorIdentity("pymupdf", "1.0.0", CONFIGURATION_FINGERPRINT),
    )


def _seed_document_and_run(session, *, sha: str = "e" * 64, policy_number: str = "POL-SEED"):
    policy = _policy(policy_number=policy_number)
    session.add(policy)
    session.flush()
    document = Document(
        tenant_id=1,
        sha256=sha,
        document_type="policy_declaration",
        source_channel="extraction",
        parse_status="extracted",
        review_status="completed",
        policy_id=policy.id,
    )
    session.add(document)
    session.flush()
    run = ExtractionRun(
        tenant_id=1,
        correlation_id=f"cand-{policy_number}",
        document_sha256=sha,
        status="succeeded",
        document_id=document.id,
        policy_id=policy.id,
        started_at=datetime.utcnow(),
        completed_at=datetime.utcnow(),
    )
    session.add(run)
    session.flush()
    return document, run


def test_candidate_persistence_mode_resolver_and_threading(mock_db_session, monkeypatch):
    assert RuntimeSettings.from_env({}).candidate_persistence_mode == "disabled"
    assert (
        RuntimeSettings.from_env({"CANDIDATE_PERSISTENCE_MODE": " SHADOW "})
        .candidate_persistence_mode
        == "shadow"
    )
    with pytest.raises(ValueError, match="CANDIDATE_PERSISTENCE_MODE"):
        resolve_candidate_persistence_mode({"CANDIDATE_PERSISTENCE_MODE": "enabled"})

    monkeypatch.delenv("CANDIDATE_PERSISTENCE_MODE", raising=False)
    fake_st = SimpleNamespace(
        session_state={"CANDIDATE_PERSISTENCE_MODE": "shadow"},
        secrets={"CANDIDATE_PERSISTENCE_MODE": "disabled"},
    )
    assert runtime_settings_from_streamlit(fake_st).candidate_persistence_mode == "disabled"
    fake_st.secrets["CANDIDATE_PERSISTENCE_MODE"] = "shadow"
    assert runtime_settings_from_streamlit(fake_st).candidate_persistence_mode == "shadow"

    runtime = AppRuntime(
        engine=mock_db_session.get_bind(),
        settings=RuntimeSettings(candidate_persistence_mode="shadow"),
    )
    service = runtime.extraction_jobs(mock_db_session)
    assert service.candidate_persistence_mode == "shadow"


def test_persist_policy_number_candidates_success(tmp_path):
    engine = init_db(str(tmp_path / "cand-success.db"))
    representation = _representation_with_words("Policy", "Number", "ABC-12345")

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-SUCCESS")
        core = persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        assert core.status == "persisted"
        outcome = persist_policy_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.component_run_id is not None
    assert outcome.candidate_count >= 1
    assert outcome.valid_candidate_count >= 1
    assert outcome.evidence_link_count >= 1
    assert outcome.unresolved_evidence_count == 0

    with UnitOfWork(engine) as uow:
        extractor_runs = (
            uow.session.query(PipelineComponentRun)
            .filter_by(component_type=COMPONENT_TYPE_FIELD_EXTRACTOR)
            .all()
        )
        assert len(extractor_runs) == 1
        assert extractor_runs[0].id == outcome.component_run_id
        assert extractor_runs[0].duration_ms is not None
        assert extractor_runs[0].implementation_name == POLICY_NUMBER_EXTRACTOR_NAME
        assert extractor_runs[0].implementation_version == POLICY_NUMBER_EXTRACTOR_VERSION
        assert extractor_runs[0].config_fingerprint == POLICY_NUMBER_CONFIGURATION_FINGERPRINT
        assert extractor_runs[0].tenant_id == 1

        candidates = uow.session.query(ExtractionCandidate).all()
        assert len(candidates) == outcome.candidate_count
        assert all(c.field_name == POLICY_NUMBER_FIELD for c in candidates)
        assert all(c.tenant_id == 1 for c in candidates)
        assert any(c.validation_status == "valid" for c in candidates)
        assert all(c.entity_type is None for c in candidates)
        assert all(c.entity_key is None for c in candidates)
        assert all(c.ordinal is None for c in candidates)

        evidence = uow.session.query(ExtractionCandidateEvidence).all()
        assert len(evidence) == outcome.evidence_link_count
        regions = {r.id: r for r in uow.session.query(DocumentRegion).all()}
        pages = {p.id: p for p in uow.session.query(DocumentPage).all()}
        for row in evidence:
            region = regions[row.region_id]
            page = pages[region.page_id]
            assert region.region_type == "word"
            assert row.page_number == page.page_number
            assert row.tenant_id == 1

        fields = uow.session.query(ExtractedField).all()
        assert all(getattr(f, "selected_candidate_id", None) is None for f in fields)


def test_candidate_duration_covers_extract_through_evidence_flush(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "candidate-persist-timing.db"))
    representation = _representation_with_words("Policy", "Number", "ABC-12345")
    started_at = datetime(2024, 1, 1, 12, 0, 0)
    completed_at = datetime(2024, 1, 1, 12, 0, 1)

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(
            uow.session, policy_number="POL-TIMING-CANDIDATE"
        )
        core = persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        assert core.status == "persisted"

        clock = _DeterministicClock()
        _FixedUtcNow.values = [started_at, completed_at]
        monkeypatch.setattr(
            candidate_persistence_module,
            "time",
            SimpleNamespace(perf_counter=clock),
        )
        monkeypatch.setattr(candidate_persistence_module, "datetime", _FixedUtcNow)

        def extract_with_elapsed_time(_representation):
            clock.advance(7)
            return (
                FieldCandidate(
                    field_name=POLICY_NUMBER_FIELD,
                    value="ABC-12345",
                    producer_id="test",
                    evidence_refs=("page=1;word=0",),
                ),
            )

        monkeypatch.setattr(
            "core.application.candidate_persistence.extract_policy_number_candidates",
            extract_with_elapsed_time,
        )
        original_flush = uow.session.flush

        def tracked_flush(*args, **kwargs):
            had_work = bool(uow.session.new or uow.session.dirty or uow.session.deleted)
            includes_final_evidence = any(
                isinstance(row, ExtractionCandidateEvidence) for row in uow.session.new
            )
            result = original_flush(*args, **kwargs)
            if had_work:
                clock.advance(100 if includes_final_evidence else 1)
            return result

        monkeypatch.setattr(uow.session, "flush", tracked_flush)
        outcome = persist_policy_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.duration_ms is not None
    assert outcome.duration_ms >= 107
    with UnitOfWork(engine) as uow:
        component_run = (
            uow.session.query(PipelineComponentRun)
            .filter_by(component_type=COMPONENT_TYPE_FIELD_EXTRACTOR)
            .one()
        )
        assert component_run.duration_ms is not None
        assert component_run.duration_ms >= 107
        assert component_run.duration_ms <= outcome.duration_ms
        assert component_run.started_at == started_at
        assert component_run.completed_at == completed_at
        assert component_run.completed_at > component_run.started_at


def test_persist_empty_candidates_still_writes_component_run(tmp_path):
    engine = init_db(str(tmp_path / "cand-empty.db"))
    representation = _representation_with_words("Hello", "World", "Only")

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-EMPTY")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        outcome = persist_policy_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.candidate_count == 0
    assert outcome.evidence_link_count == 0
    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(component_type=COMPONENT_TYPE_FIELD_EXTRACTOR)
            .count()
            == 1
        )
        assert uow.session.query(ExtractionCandidate).count() == 0
        assert uow.session.query(ExtractionCandidateEvidence).count() == 0


def test_persist_invalid_and_competing_candidates(tmp_path):
    engine = init_db(str(tmp_path / "cand-invalid.db"))
    # Valid + too-short value after a second label (AB is too short).
    representation = _representation_with_words(
        "Policy", "Number", "VALID-12345", "Policy", "No", "AB"
    )

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-INVALID")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        outcome = persist_policy_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.candidate_count >= 2
    with UnitOfWork(engine) as uow:
        statuses = {
            row.validation_status for row in uow.session.query(ExtractionCandidate).all()
        }
        assert "valid" in statuses
        assert "invalid" in statuses
        invalid = (
            uow.session.query(ExtractionCandidate)
            .filter_by(validation_status="invalid")
            .all()
        )
        assert invalid
        assert all(row.validation_reason_code for row in invalid)


def test_persist_append_coexists_via_document_core(tmp_path):
    engine = init_db(str(tmp_path / "cand-idempotent.db"))
    first = _representation_with_words("Policy", "Number", "FIRST-12345")
    second = _representation_with_words("Policy", "Number", "SECOND-99999")

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-IDEM")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        first_outcome = persist_policy_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        assert first_outcome.status == "persisted"

        second_core = persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        assert second_core.status == "persisted"
        second_outcome = persist_policy_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        uow.commit()

    assert second_outcome.status == "persisted"
    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(component_type=COMPONENT_TYPE_FIELD_EXTRACTOR)
            .count()
            == 2
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(component_type=COMPONENT_TYPE_DOCUMENT_PROCESSOR)
            .count()
            == 2
        )
        candidates = uow.session.query(ExtractionCandidate).all()
        assert len(candidates) == first_outcome.candidate_count + second_outcome.candidate_count
        assert any("SECOND" in str(c.normalized_value) for c in candidates)
        assert any("FIRST" in str(c.normalized_value) for c in candidates)
        latest_processor_id = (
            uow.session.query(PipelineComponentRun.id)
            .filter_by(component_type=COMPONENT_TYPE_DOCUMENT_PROCESSOR)
            .order_by(PipelineComponentRun.id.desc())
            .limit(1)
            .scalar()
        )
        second_candidate_ids = [
            int(c.id)
            for c in candidates
            if "SECOND" in str(c.normalized_value)
        ]
        second_evidence = (
            uow.session.query(ExtractionCandidateEvidence)
            .filter(ExtractionCandidateEvidence.candidate_id.in_(second_candidate_ids))
            .all()
        )
        assert second_evidence
        region_ids = {int(e.region_id) for e in second_evidence}
        regions = (
            uow.session.query(DocumentRegion)
            .filter(DocumentRegion.id.in_(region_ids))
            .all()
        )
        assert regions
        assert all(int(r.component_run_id) == int(latest_processor_id) for r in regions)


def test_build_word_region_index_empty_without_processor_run(tmp_path):
    engine = init_db(str(tmp_path / "cand-empty-index.db"))
    with UnitOfWork(engine) as uow:
        document, _run = _seed_document_and_run(uow.session, policy_number="POL-EMPTY-IDX")
        index = _build_word_region_index(
            uow.session, tenant_id=1, document_id=int(document.id)
        )
        assert index == {}


def test_unresolved_evidence_ref_skipped(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "cand-unresolved.db"))
    representation = _representation_with_words("Policy", "Number", "ABC-12345")

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-UNRES")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )

        def fake_extract(_representation):
            return (
                FieldCandidate(
                    field_name=POLICY_NUMBER_FIELD,
                    value="ABC-12345",
                    producer_id="test",
                    evidence_refs=("page=1;word=0", "page=99;word=0", "not-a-ref"),
                ),
            )

        monkeypatch.setattr(
            "core.application.candidate_persistence.extract_policy_number_candidates",
            fake_extract,
        )
        outcome = persist_policy_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.candidate_count == 1
    assert outcome.unresolved_evidence_count == 2
    assert outcome.evidence_link_count == 1
    with UnitOfWork(engine) as uow:
        assert uow.session.query(ExtractionCandidate).count() == 1
        assert uow.session.query(ExtractionCandidateEvidence).count() == 1


def test_extractor_failure_rolls_back_savepoint(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "cand-extract-fail.db"))
    representation = _representation_with_words("Policy", "Number", "ABC-12345")

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-XFAIL")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        monkeypatch.setattr(
            "core.application.candidate_persistence.extract_policy_number_candidates",
            lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("boom")),
        )
        outcome = persist_policy_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "failed"
    assert outcome.reason_code == "extractor_failed"
    assert outcome.component_run_id is None
    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(component_type=COMPONENT_TYPE_DOCUMENT_PROCESSOR)
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(component_type=COMPONENT_TYPE_FIELD_EXTRACTOR)
            .count()
            == 0
        )
        assert uow.session.query(ExtractionCandidate).count() == 0


def test_tenant_mismatch_refuses_rows(tmp_path):
    engine = init_db(str(tmp_path / "cand-tenant.db"))
    representation = _representation_with_words("Policy", "Number", "ABC-12345")

    with UnitOfWork(engine) as uow:
        policy = _policy(policy_number="POL-TENANT")
        uow.session.add(policy)
        uow.session.flush()
        document = Document(
            tenant_id=1,
            sha256="f" * 64,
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
            correlation_id="cand-tenant",
            document_sha256=document.sha256,
            status="succeeded",
            document_id=document.id,
            policy_id=policy.id,
            started_at=datetime.utcnow(),
        )
        uow.session.add(run)
        uow.session.flush()
        outcome = persist_policy_number_candidates(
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
        assert uow.session.query(ExtractionCandidate).count() == 0


def test_shadow_save_persists_candidates_and_evidence(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "cand-shadow-save.db"))
    store = InMemoryArtifactStore()
    pdf = _pdf_with_text("Policy Number ABC-12345")
    job_uuid, _sha, _content = _seed_user_and_job(
        engine, store, idempotency_key="cand-shadow-1", pdf=pdf
    )
    _execute_with_payload(
        engine,
        store,
        job_uuid,
        _saveable_payload(policy_number="POL-SHADOW-CAND"),
        pdf=pdf,
    )

    events: list[dict] = []
    telemetry_events: list[dict] = []

    def capture_event(event_name, **kwargs):
        if event_name == "candidate_persistence_observed":
            telemetry_events.append(kwargs)
        return {"event": event_name}

    monkeypatch.setattr("core.application.extraction_jobs.log_event", capture_event)

    with UnitOfWork(engine) as uow:
        service = ExtractionJobService(
            uow.session,
            store,
            actor=_actor(),
            document_core_persistence_mode="shadow",
            candidate_persistence_mode="shadow",
        )
        original_emit = service._emit_candidate_persistence_telemetry

        def capture(outcome):
            events.append(
                {
                    "status": outcome.status,
                    "reason_code": outcome.reason_code,
                    "candidate_count": outcome.candidate_count,
                    "component_run_id": outcome.component_run_id,
                    "field_name": outcome.field_name,
                }
            )
            return original_emit(outcome)

        service._emit_candidate_persistence_telemetry = capture  # type: ignore[method-assign]
        result = service.save_review_for_job(job_uuid, idempotency_key="cand-shadow-save-1")
        uow.commit()

    assert result.success is True
    assert result.disposition == "saved"
    assert events
    assert events[0]["status"] == "persisted"
    assert all(event["component_run_id"] is not None for event in events)

    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(component_type=COMPONENT_TYPE_DOCUMENT_PROCESSOR)
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(component_type=COMPONENT_TYPE_FIELD_EXTRACTOR)
            .count()
            == 9
        )
        component_runs = (
            uow.session.query(PipelineComponentRun)
            .filter_by(component_type=COMPONENT_TYPE_FIELD_EXTRACTOR)
            .all()
        )
        assert all(run.duration_ms is not None for run in component_runs)
        component_run_ids = {int(run.id) for run in component_runs}
        assert uow.session.query(ExtractionCandidate).count() >= 1
        assert uow.session.query(ExtractionCandidateEvidence).count() >= 1
        fields = uow.session.query(ExtractedField).all()
        assert all(f.selected_candidate_id is None for f in fields)
        assert all(f.resolution_method is None for f in fields)

    assert {int(event["metadata"]["component_run_id"]) for event in telemetry_events} == component_run_ids
    with UnitOfWork(engine) as uow:
        app_events = uow.session.query(AppEvent).filter_by(
            event_name="candidate_persistence_observed"
        ).all()
        assert len(app_events) == 9
        assert {
            int(event.metadata_json["component_run_id"]) for event in app_events
        } == component_run_ids


def test_flag_disabled_skips_candidate_writes(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "cand-disabled.db"))
    store = InMemoryArtifactStore()
    pdf = _pdf_with_text("Policy Number ABC-12345")
    job_uuid, _sha, _ = _seed_user_and_job(
        engine, store, idempotency_key="cand-disabled-1", pdf=pdf
    )
    _execute_with_payload(
        engine,
        store,
        job_uuid,
        _saveable_payload(policy_number="POL-CAND-OFF"),
        pdf=pdf,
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
            document_core_persistence_mode="shadow",
            candidate_persistence_mode="disabled",
        )
        result = service.save_review_for_job(job_uuid, idempotency_key="cand-disabled-save-1")
        uow.commit()

    assert result.success is True
    assert "candidate_persistence_observed" not in telemetry_events
    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(component_type=COMPONENT_TYPE_DOCUMENT_PROCESSOR)
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(component_type=COMPONENT_TYPE_FIELD_EXTRACTOR)
            .count()
            == 0
        )
        assert uow.session.query(ExtractionCandidate).count() == 0


def test_core_dependency_skips_regions_missing(tmp_path):
    engine = init_db(str(tmp_path / "cand-regions-missing.db"))
    store = InMemoryArtifactStore()
    pdf = _pdf_with_text("Policy Number ABC-12345")
    job_uuid, _sha, _ = _seed_user_and_job(
        engine, store, idempotency_key="cand-missing-1", pdf=pdf
    )
    _execute_with_payload(
        engine,
        store,
        job_uuid,
        _saveable_payload(policy_number="POL-CAND-MISS"),
        pdf=pdf,
    )

    outcomes: list[CandidatePersistenceOutcome] = []
    with UnitOfWork(engine) as uow:
        service = ExtractionJobService(
            uow.session,
            store,
            actor=_actor(),
            document_core_persistence_mode="disabled",
            candidate_persistence_mode="shadow",
        )

        def capture(outcome):
            outcomes.append(outcome)

        service._emit_candidate_persistence_telemetry = capture  # type: ignore[method-assign]
        result = service.save_review_for_job(job_uuid, idempotency_key="cand-missing-save-1")
        uow.commit()

    assert result.success is True
    assert outcomes
    assert outcomes[0].status == "skipped"
    assert outcomes[0].reason_code == "regions_missing"
    assert outcomes[0].component_run_id is None
    with UnitOfWork(engine) as uow:
        assert uow.session.query(ExtractionCandidate).count() == 0
        assert uow.session.query(DocumentPage).count() == 0
        app_events = uow.session.query(AppEvent).filter_by(
            event_name="candidate_persistence_observed"
        ).all()
        assert len(app_events) == 9
        assert all(
            "component_run_id" not in (event.metadata_json or {})
            for event in app_events
        )


def test_baseline_save_unchanged_with_candidate_flag(tmp_path):
    engine = init_db(str(tmp_path / "cand-baseline.db"))
    store = InMemoryArtifactStore()
    pdf = _minimal_pdf()

    def _run(key: str, policy_number: str, *, cand_mode: str):
        job_uuid, _sha, _ = _seed_user_and_job(
            engine, store, idempotency_key=key, pdf=pdf
        )
        _execute_with_payload(
            engine,
            store,
            job_uuid,
            _saveable_payload(policy_number=policy_number),
            pdf=pdf,
        )

        with UnitOfWork(engine) as uow:
            result = ExtractionJobService(
                uow.session,
                store,
                actor=_actor(),
                document_core_persistence_mode="shadow",
                candidate_persistence_mode=cand_mode,
            ).save_review_for_job(job_uuid, idempotency_key=f"{key}-save")
            uow.commit()
            return result

    off = _run("cand-base-off", "POL-CAND-BASE-OFF", cand_mode="disabled")
    on = _run("cand-base-on", "POL-CAND-BASE-ON", cand_mode="shadow")
    assert off.success is True and on.success is True
    assert off.disposition == on.disposition == "saved"
    assert off.policy_id is not None and on.policy_id is not None


def test_telemetry_allowlist_excludes_values():
    outcome = CandidatePersistenceOutcome(
        status="persisted",
        reason_code=None,
        component_run_id=123,
        candidate_count=1,
        valid_candidate_count=1,
        evidence_link_count=2,
        unresolved_evidence_count=0,
        duration_ms=9,
        field_name=POLICY_NUMBER_FIELD,
        extractor_name=POLICY_NUMBER_EXTRACTOR_NAME,
        extractor_version=POLICY_NUMBER_EXTRACTOR_VERSION,
        configuration_fingerprint=POLICY_NUMBER_CONFIGURATION_FINGERPRINT,
    )
    captured: dict = {}

    def fake_log_event(event_name, **kwargs):
        captured["event"] = event_name
        captured.update(kwargs)
        return {"event": event_name}

    import core.application.extraction_jobs as extraction_jobs

    previous = extraction_jobs.log_event
    extraction_jobs.log_event = fake_log_event
    try:
        ExtractionJobService._emit_candidate_persistence_telemetry(outcome)
    finally:
        extraction_jobs.log_event = previous

    assert captured["event"] == "candidate_persistence_observed"
    metadata = captured["metadata"]
    expected_keys = {
        "stage",
        "mode",
        "reason_code",
        "field_name",
        "candidate_count",
        "valid_candidate_count",
        "evidence_link_count",
        "unresolved_evidence_count",
        "extractor_name",
        "extractor_version",
        "configuration_fingerprint",
        "provider_call_count",
        "retry_count",
        "estimated_cost_usd",
        "component_run_id",
    }
    assert set(metadata.keys()) == expected_keys
    forbidden = {
        "text",
        "filename",
        "policy_number",
        "raw_value",
        "normalized_value",
        "snippet",
        "content",
    }
    assert forbidden.isdisjoint(metadata.keys())
    assert metadata["stage"] == "candidate_persistence"
    assert metadata["field_name"] == POLICY_NUMBER_FIELD
    assert metadata["extractor_name"] == POLICY_NUMBER_EXTRACTOR_NAME
    assert metadata["extractor_version"] == POLICY_NUMBER_EXTRACTOR_VERSION
    assert metadata["configuration_fingerprint"] == POLICY_NUMBER_CONFIGURATION_FINGERPRINT
    assert metadata["provider_call_count"] == 0
    assert metadata["estimated_cost_usd"] == 0.0
    assert metadata["component_run_id"] == 123


def test_persist_effective_date_candidates_success(tmp_path):
    engine = init_db(str(tmp_path / "eff-success.db"))
    representation = _representation_with_words("Effective", "Date", "01/15/2024")

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-EFF-OK")
        core = persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        assert core.status == "persisted"
        outcome = persist_effective_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.field_name == EFFECTIVE_DATE_FIELD
    assert outcome.extractor_name == EFFECTIVE_DATE_EXTRACTOR_NAME
    assert outcome.candidate_count >= 1
    assert outcome.valid_candidate_count >= 1
    assert outcome.evidence_link_count >= 1

    with UnitOfWork(engine) as uow:
        extractor_runs = (
            uow.session.query(PipelineComponentRun)
            .filter_by(component_type=COMPONENT_TYPE_FIELD_EXTRACTOR)
            .all()
        )
        assert len(extractor_runs) == 1
        assert extractor_runs[0].implementation_name == EFFECTIVE_DATE_EXTRACTOR_NAME
        assert extractor_runs[0].implementation_version == EFFECTIVE_DATE_EXTRACTOR_VERSION
        assert extractor_runs[0].config_fingerprint == EFFECTIVE_DATE_CONFIGURATION_FINGERPRINT

        candidates = uow.session.query(ExtractionCandidate).all()
        assert len(candidates) == outcome.candidate_count
        assert all(c.field_name == EFFECTIVE_DATE_FIELD for c in candidates)
        assert all(c.tenant_id == 1 for c in candidates)
        assert any(c.validation_status == "valid" for c in candidates)
        assert any(c.normalized_value == "2024-01-15" for c in candidates)

        evidence = uow.session.query(ExtractionCandidateEvidence).all()
        assert len(evidence) == outcome.evidence_link_count
        regions = {r.id: r for r in uow.session.query(DocumentRegion).all()}
        pages = {p.id: p for p in uow.session.query(DocumentPage).all()}
        for row in evidence:
            region = regions[row.region_id]
            page = pages[region.page_id]
            assert region.region_type == "word"
            assert row.page_number == page.page_number


def test_persist_effective_date_empty_still_writes_component_run(tmp_path):
    engine = init_db(str(tmp_path / "eff-empty.db"))
    representation = _representation_with_words("Policy", "Number", "ABC-12345")

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-EFF-EMPTY")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        outcome = persist_effective_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.candidate_count == 0
    assert outcome.field_name == EFFECTIVE_DATE_FIELD
    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=EFFECTIVE_DATE_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=EFFECTIVE_DATE_FIELD)
            .count()
            == 0
        )


def test_persist_effective_date_invalid_implausible_year(tmp_path):
    engine = init_db(str(tmp_path / "eff-invalid.db"))
    representation = _representation_with_words(
        "Effective", "Date", "01/15/1889", "Effective", "Date", "01/15/2024"
    )

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-EFF-INV")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        outcome = persist_effective_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.candidate_count >= 2
    with UnitOfWork(engine) as uow:
        rows = (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=EFFECTIVE_DATE_FIELD)
            .all()
        )
        statuses = {row.validation_status for row in rows}
        assert "valid" in statuses
        assert "invalid" in statuses
        invalid = [row for row in rows if row.validation_status == "invalid"]
        assert any(row.validation_reason_code == "implausible_year" for row in invalid)


def test_persist_both_fields_in_one_save(tmp_path):
    engine = init_db(str(tmp_path / "both-fields.db"))
    representation = _representation_with_words(
        "Policy", "Number", "ABC-12345", "Effective", "Date", "01/15/2024"
    )

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-BOTH")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        pn = persist_policy_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        ed = persist_effective_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert pn.status == "persisted"
    assert ed.status == "persisted"
    assert pn.candidate_count >= 1
    assert ed.candidate_count >= 1

    with UnitOfWork(engine) as uow:
        runs = (
            uow.session.query(PipelineComponentRun)
            .filter_by(component_type=COMPONENT_TYPE_FIELD_EXTRACTOR)
            .all()
        )
        names = {r.implementation_name for r in runs}
        assert names == {POLICY_NUMBER_EXTRACTOR_NAME, EFFECTIVE_DATE_EXTRACTOR_NAME}
        assert (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=POLICY_NUMBER_FIELD)
            .count()
            >= 1
        )
        assert (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=EFFECTIVE_DATE_FIELD)
            .count()
            >= 1
        )


def test_append_coexists_both_fields(tmp_path):
    engine = init_db(str(tmp_path / "both-idempotent.db"))
    first = _representation_with_words(
        "Policy", "Number", "FIRST-12345", "Effective", "Date", "01/15/2024"
    )
    second = _representation_with_words(
        "Policy", "Number", "SECOND-99999", "Effective", "Date", "06/01/2025"
    )

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-BOTH-IDEM")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_policy_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_effective_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )

        second_core = persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        assert second_core.status == "persisted"
        persist_policy_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        persist_effective_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        uow.commit()

    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(component_type=COMPONENT_TYPE_FIELD_EXTRACTOR)
            .count()
            == 4
        )
        pn_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=POLICY_NUMBER_FIELD)
            .all()
        ]
        ed_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=EFFECTIVE_DATE_FIELD)
            .all()
        ]
        assert any("SECOND" in v for v in pn_values)
        assert any("FIRST" in v for v in pn_values)
        assert "2025-06-01" in ed_values
        assert "2024-01-15" in ed_values


def test_effective_date_unresolved_evidence_ref_skipped(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "eff-unresolved.db"))
    representation = _representation_with_words("Effective", "Date", "01/15/2024")

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-EFF-UNRES")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )

        def fake_extract(_representation):
            return (
                FieldCandidate(
                    field_name=EFFECTIVE_DATE_FIELD,
                    value="01/15/2024",
                    producer_id="test",
                    evidence_refs=("page=1;word=0", "page=99;word=0", "not-a-ref"),
                ),
            )

        monkeypatch.setattr(
            "core.application.candidate_persistence.extract_effective_date_candidates",
            fake_extract,
        )
        outcome = persist_effective_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.candidate_count == 1
    assert outcome.unresolved_evidence_count == 2
    assert outcome.evidence_link_count == 1


def test_effective_date_tenant_mismatch_refuses_rows(tmp_path):
    engine = init_db(str(tmp_path / "eff-tenant.db"))
    representation = _representation_with_words("Effective", "Date", "01/15/2024")

    with UnitOfWork(engine) as uow:
        policy = _policy(policy_number="POL-EFF-TENANT")
        uow.session.add(policy)
        uow.session.flush()
        document = Document(
            tenant_id=1,
            sha256="a" * 64,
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
            correlation_id="eff-tenant",
            document_sha256=document.sha256,
            status="succeeded",
            document_id=document.id,
            policy_id=policy.id,
            started_at=datetime.utcnow(),
        )
        uow.session.add(run)
        uow.session.flush()
        outcome = persist_effective_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "failed"
    assert outcome.reason_code == "tenant_mismatch"
    assert outcome.field_name == EFFECTIVE_DATE_FIELD
    with UnitOfWork(engine) as uow:
        assert uow.session.query(ExtractionCandidate).count() == 0


def test_field_independence_effective_date_failure(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "indep-eff-fail.db"))
    store = InMemoryArtifactStore()
    pdf = _pdf_with_policy_and_effective_date()
    job_uuid, _sha, _ = _seed_user_and_job(
        engine, store, idempotency_key="indep-eff-1", pdf=pdf
    )
    _execute_with_payload(
        engine,
        store,
        job_uuid,
        _saveable_payload(policy_number="POL-INDEP-EFF"),
        pdf=pdf,
    )

    outcomes: list[CandidatePersistenceOutcome] = []
    with UnitOfWork(engine) as uow:
        service = ExtractionJobService(
            uow.session,
            store,
            actor=_actor(),
            document_core_persistence_mode="shadow",
            candidate_persistence_mode="shadow",
        )
        monkeypatch.setattr(
            "core.application.candidate_persistence.extract_effective_date_candidates",
            lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("eff boom")),
        )

        def capture(outcome):
            outcomes.append(outcome)

        service._emit_candidate_persistence_telemetry = capture  # type: ignore[method-assign]
        result = service.save_review_for_job(job_uuid, idempotency_key="indep-eff-save-1")
        uow.commit()

    assert result.success is True
    assert result.disposition == "saved"
    by_field = {o.field_name: o for o in outcomes}
    assert by_field[POLICY_NUMBER_FIELD].status == "persisted"
    assert by_field[EFFECTIVE_DATE_FIELD].status == "failed"
    assert by_field[EFFECTIVE_DATE_FIELD].reason_code == "extractor_failed"

    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=POLICY_NUMBER_FIELD)
            .count()
            >= 1
        )
        failed_events = uow.session.query(AppEvent).filter_by(
            event_name="candidate_persistence_observed",
            status="failed",
        ).all()
        assert failed_events
        assert all(
            "component_run_id" not in (event.metadata_json or {})
            for event in failed_events
        )
        assert (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=EFFECTIVE_DATE_FIELD)
            .count()
            == 0
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=POLICY_NUMBER_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=EFFECTIVE_DATE_EXTRACTOR_NAME,
            )
            .count()
            == 0
        )


def test_field_independence_policy_number_failure(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "indep-pn-fail.db"))
    store = InMemoryArtifactStore()
    pdf = _pdf_with_policy_and_effective_date()
    job_uuid, _sha, _ = _seed_user_and_job(
        engine, store, idempotency_key="indep-pn-1", pdf=pdf
    )
    _execute_with_payload(
        engine,
        store,
        job_uuid,
        _saveable_payload(policy_number="POL-INDEP-PN"),
        pdf=pdf,
    )

    outcomes: list[CandidatePersistenceOutcome] = []
    with UnitOfWork(engine) as uow:
        service = ExtractionJobService(
            uow.session,
            store,
            actor=_actor(),
            document_core_persistence_mode="shadow",
            candidate_persistence_mode="shadow",
        )
        monkeypatch.setattr(
            "core.application.candidate_persistence.extract_policy_number_candidates",
            lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("pn boom")),
        )

        def capture(outcome):
            outcomes.append(outcome)

        service._emit_candidate_persistence_telemetry = capture  # type: ignore[method-assign]
        result = service.save_review_for_job(job_uuid, idempotency_key="indep-pn-save-1")
        uow.commit()

    assert result.success is True
    assert result.disposition == "saved"
    by_field = {o.field_name: o for o in outcomes}
    assert by_field[POLICY_NUMBER_FIELD].status == "failed"
    assert by_field[POLICY_NUMBER_FIELD].reason_code == "extractor_failed"
    assert by_field[EFFECTIVE_DATE_FIELD].status == "persisted"

    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=POLICY_NUMBER_FIELD)
            .count()
            == 0
        )
        assert (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=EFFECTIVE_DATE_FIELD)
            .count()
            >= 1
        )


def test_shadow_save_emits_per_field_telemetry(tmp_path):
    engine = init_db(str(tmp_path / "per-field-telem.db"))
    store = InMemoryArtifactStore()
    pdf = _pdf_with_policy_and_effective_date()
    job_uuid, _sha, _ = _seed_user_and_job(
        engine, store, idempotency_key="telem-both-1", pdf=pdf
    )
    _execute_with_payload(
        engine,
        store,
        job_uuid,
        _saveable_payload(policy_number="POL-TELEM-BOTH"),
        pdf=pdf,
    )

    outcomes: list[CandidatePersistenceOutcome] = []
    with UnitOfWork(engine) as uow:
        service = ExtractionJobService(
            uow.session,
            store,
            actor=_actor(),
            document_core_persistence_mode="shadow",
            candidate_persistence_mode="shadow",
        )

        def capture(outcome):
            outcomes.append(outcome)

        service._emit_candidate_persistence_telemetry = capture  # type: ignore[method-assign]
        result = service.save_review_for_job(job_uuid, idempotency_key="telem-both-save-1")
        uow.commit()

    assert result.success is True
    assert len(outcomes) == 9
    assert outcomes[0].field_name == POLICY_NUMBER_FIELD
    assert outcomes[1].field_name == EFFECTIVE_DATE_FIELD
    assert outcomes[2].field_name == EXPIRATION_DATE_FIELD
    assert outcomes[3].field_name == INSURED_NAME_FIELD
    assert outcomes[4].field_name == CARRIER_NAME_FIELD
    assert outcomes[5].field_name == UNDERWRITER_NAME_FIELD
    assert outcomes[6].field_name == NAIC_NUMBER_FIELD
    assert outcomes[7].field_name == FORM_NUMBER_FIELD
    assert outcomes[8].field_name == VIN_FIELD
    assert all(o.status == "persisted" for o in outcomes)
    assert outcomes[0].extractor_name == POLICY_NUMBER_EXTRACTOR_NAME
    assert outcomes[1].extractor_name == EFFECTIVE_DATE_EXTRACTOR_NAME
    assert outcomes[2].extractor_name == EXPIRATION_DATE_EXTRACTOR_NAME
    assert outcomes[3].extractor_name == INSURED_NAME_EXTRACTOR_NAME
    assert outcomes[4].extractor_name == CARRIER_NAME_EXTRACTOR_NAME
    assert outcomes[5].extractor_name == UNDERWRITER_NAME_EXTRACTOR_NAME
    assert outcomes[6].extractor_name == NAIC_NUMBER_EXTRACTOR_NAME
    assert outcomes[7].extractor_name == FORM_NUMBER_EXTRACTOR_NAME
    assert outcomes[8].extractor_name == VIN_EXTRACTOR_NAME

    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(component_type=COMPONENT_TYPE_FIELD_EXTRACTOR)
            .count()
            == 9
        )
        assert (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=EFFECTIVE_DATE_FIELD)
            .count()
            >= 1
        )


def test_core_dependency_emits_skip_per_field(tmp_path):
    engine = init_db(str(tmp_path / "skip-per-field.db"))
    store = InMemoryArtifactStore()
    pdf = _pdf_with_text("Policy Number ABC-12345")
    job_uuid, _sha, _ = _seed_user_and_job(
        engine, store, idempotency_key="skip-per-1", pdf=pdf
    )
    _execute_with_payload(
        engine,
        store,
        job_uuid,
        _saveable_payload(policy_number="POL-SKIP-PER"),
        pdf=pdf,
    )

    outcomes: list[CandidatePersistenceOutcome] = []
    with UnitOfWork(engine) as uow:
        service = ExtractionJobService(
            uow.session,
            store,
            actor=_actor(),
            document_core_persistence_mode="disabled",
            candidate_persistence_mode="shadow",
        )

        def capture(outcome):
            outcomes.append(outcome)

        service._emit_candidate_persistence_telemetry = capture  # type: ignore[method-assign]
        result = service.save_review_for_job(job_uuid, idempotency_key="skip-per-save-1")
        uow.commit()

    assert result.success is True
    assert len(outcomes) == 9
    assert {o.field_name for o in outcomes} == {
        POLICY_NUMBER_FIELD,
        EFFECTIVE_DATE_FIELD,
        EXPIRATION_DATE_FIELD,
        INSURED_NAME_FIELD,
        CARRIER_NAME_FIELD,
        UNDERWRITER_NAME_FIELD,
        NAIC_NUMBER_FIELD,
        FORM_NUMBER_FIELD,
        VIN_FIELD,
    }
    assert all(o.status == "skipped" for o in outcomes)
    assert all(o.reason_code == "regions_missing" for o in outcomes)
    assert outcomes[0].extractor_name == POLICY_NUMBER_EXTRACTOR_NAME
    assert outcomes[1].extractor_name == EFFECTIVE_DATE_EXTRACTOR_NAME
    assert outcomes[2].extractor_name == EXPIRATION_DATE_EXTRACTOR_NAME
    assert outcomes[3].extractor_name == INSURED_NAME_EXTRACTOR_NAME
    assert outcomes[4].extractor_name == CARRIER_NAME_EXTRACTOR_NAME
    assert outcomes[5].extractor_name == UNDERWRITER_NAME_EXTRACTOR_NAME
    assert outcomes[6].extractor_name == NAIC_NUMBER_EXTRACTOR_NAME
    assert outcomes[7].extractor_name == FORM_NUMBER_EXTRACTOR_NAME
    assert outcomes[8].extractor_name == VIN_EXTRACTOR_NAME


def test_telemetry_identity_from_effective_date_outcome():
    outcome = CandidatePersistenceOutcome(
        status="persisted",
        reason_code=None,
        candidate_count=2,
        valid_candidate_count=1,
        evidence_link_count=1,
        unresolved_evidence_count=0,
        duration_ms=4,
        field_name=EFFECTIVE_DATE_FIELD,
        extractor_name=EFFECTIVE_DATE_EXTRACTOR_NAME,
        extractor_version=EFFECTIVE_DATE_EXTRACTOR_VERSION,
        configuration_fingerprint=EFFECTIVE_DATE_CONFIGURATION_FINGERPRINT,
    )
    captured: dict = {}

    def fake_log_event(event_name, **kwargs):
        captured["event"] = event_name
        captured.update(kwargs)
        return {"event": event_name}

    import core.application.extraction_jobs as extraction_jobs

    previous = extraction_jobs.log_event
    extraction_jobs.log_event = fake_log_event
    try:
        ExtractionJobService._emit_candidate_persistence_telemetry(outcome)
    finally:
        extraction_jobs.log_event = previous

    metadata = captured["metadata"]
    assert metadata["field_name"] == EFFECTIVE_DATE_FIELD
    assert metadata["extractor_name"] == EFFECTIVE_DATE_EXTRACTOR_NAME
    assert metadata["extractor_version"] == EFFECTIVE_DATE_EXTRACTOR_VERSION
    assert metadata["configuration_fingerprint"] == EFFECTIVE_DATE_CONFIGURATION_FINGERPRINT
    forbidden = {
        "text",
        "filename",
        "effective_date",
        "raw_value",
        "normalized_value",
        "snippet",
        "content",
    }
    assert forbidden.isdisjoint(metadata.keys())


def test_persist_expiration_date_candidates_success(tmp_path):
    engine = init_db(str(tmp_path / "exp-success.db"))
    representation = _representation_with_words("Expiration", "Date", "01/15/2025")

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-EXP-OK")
        core = persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        assert core.status == "persisted"
        outcome = persist_expiration_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.field_name == EXPIRATION_DATE_FIELD
    assert outcome.extractor_name == EXPIRATION_DATE_EXTRACTOR_NAME
    assert outcome.candidate_count >= 1
    assert outcome.valid_candidate_count >= 1
    assert outcome.evidence_link_count >= 1

    with UnitOfWork(engine) as uow:
        extractor_runs = (
            uow.session.query(PipelineComponentRun)
            .filter_by(component_type=COMPONENT_TYPE_FIELD_EXTRACTOR)
            .all()
        )
        assert len(extractor_runs) == 1
        assert extractor_runs[0].implementation_name == EXPIRATION_DATE_EXTRACTOR_NAME
        assert extractor_runs[0].implementation_version == EXPIRATION_DATE_EXTRACTOR_VERSION
        assert extractor_runs[0].config_fingerprint == EXPIRATION_DATE_CONFIGURATION_FINGERPRINT

        candidates = uow.session.query(ExtractionCandidate).all()
        assert len(candidates) == outcome.candidate_count
        assert all(c.field_name == EXPIRATION_DATE_FIELD for c in candidates)
        assert all(c.tenant_id == 1 for c in candidates)
        assert any(c.validation_status == "valid" for c in candidates)
        assert any(c.normalized_value == "2025-01-15" for c in candidates)

        evidence = uow.session.query(ExtractionCandidateEvidence).all()
        assert len(evidence) == outcome.evidence_link_count
        regions = {r.id: r for r in uow.session.query(DocumentRegion).all()}
        pages = {p.id: p for p in uow.session.query(DocumentPage).all()}
        for row in evidence:
            region = regions[row.region_id]
            page = pages[region.page_id]
            assert region.region_type == "word"
            assert row.page_number == page.page_number


def test_persist_expiration_date_empty_still_writes_component_run(tmp_path):
    engine = init_db(str(tmp_path / "exp-empty.db"))
    representation = _representation_with_words("Policy", "Number", "ABC-12345")

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-EXP-EMPTY")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        outcome = persist_expiration_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.candidate_count == 0
    assert outcome.field_name == EXPIRATION_DATE_FIELD
    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=EXPIRATION_DATE_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=EXPIRATION_DATE_FIELD)
            .count()
            == 0
        )


def test_persist_expiration_date_invalid_implausible_year(tmp_path):
    engine = init_db(str(tmp_path / "exp-invalid.db"))
    representation = _representation_with_words(
        "Expiration", "Date", "01/15/1889", "Expiration", "Date", "01/15/2025"
    )

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-EXP-INV")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        outcome = persist_expiration_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.candidate_count >= 2
    with UnitOfWork(engine) as uow:
        rows = (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=EXPIRATION_DATE_FIELD)
            .all()
        )
        statuses = {row.validation_status for row in rows}
        assert "valid" in statuses
        assert "invalid" in statuses
        invalid = [row for row in rows if row.validation_status == "invalid"]
        assert any(row.validation_reason_code == "implausible_year" for row in invalid)


def test_append_coexists_all_three_fields(tmp_path):
    engine = init_db(str(tmp_path / "three-idempotent.db"))
    first = _representation_with_words(
        "Policy",
        "Number",
        "FIRST-12345",
        "Effective",
        "Date",
        "01/15/2024",
        "Expiration",
        "Date",
        "01/15/2025",
    )
    second = _representation_with_words(
        "Policy",
        "Number",
        "SECOND-99999",
        "Effective",
        "Date",
        "06/01/2025",
        "Expiration",
        "Date",
        "06/01/2026",
    )

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-THREE-IDEM")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_policy_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_effective_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_expiration_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )

        second_core = persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        assert second_core.status == "persisted"
        persist_policy_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        persist_effective_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        persist_expiration_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        uow.commit()

    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(component_type=COMPONENT_TYPE_FIELD_EXTRACTOR)
            .count()
            == 6
        )
        pn_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=POLICY_NUMBER_FIELD)
            .all()
        ]
        ed_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=EFFECTIVE_DATE_FIELD)
            .all()
        ]
        exp_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=EXPIRATION_DATE_FIELD)
            .all()
        ]
        assert any("SECOND" in v for v in pn_values)
        assert any("FIRST" in v for v in pn_values)
        assert "2025-06-01" in ed_values
        assert "2024-01-15" in ed_values
        assert "2026-06-01" in exp_values
        assert "2025-01-15" in exp_values


def test_expiration_date_unresolved_evidence_ref_skipped(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "exp-unresolved.db"))
    representation = _representation_with_words("Expiration", "Date", "01/15/2025")

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-EXP-UNRES")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )

        def fake_extract(_representation):
            return (
                FieldCandidate(
                    field_name=EXPIRATION_DATE_FIELD,
                    value="01/15/2025",
                    producer_id="test",
                    evidence_refs=("page=1;word=0", "page=99;word=0", "not-a-ref"),
                ),
            )

        monkeypatch.setattr(
            "core.application.candidate_persistence.extract_expiration_date_candidates",
            fake_extract,
        )
        outcome = persist_expiration_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.candidate_count == 1
    assert outcome.unresolved_evidence_count == 2
    assert outcome.evidence_link_count == 1


def test_expiration_date_tenant_mismatch_refuses_rows(tmp_path):
    engine = init_db(str(tmp_path / "exp-tenant.db"))
    representation = _representation_with_words("Expiration", "Date", "01/15/2025")

    with UnitOfWork(engine) as uow:
        policy = _policy(policy_number="POL-EXP-TENANT")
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
            tenant_id=2,
            correlation_id="exp-tenant",
            document_sha256=document.sha256,
            status="succeeded",
            document_id=document.id,
            policy_id=policy.id,
            started_at=datetime.utcnow(),
        )
        uow.session.add(run)
        uow.session.flush()
        outcome = persist_expiration_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "failed"
    assert outcome.reason_code == "tenant_mismatch"
    assert outcome.field_name == EXPIRATION_DATE_FIELD
    with UnitOfWork(engine) as uow:
        assert uow.session.query(ExtractionCandidate).count() == 0


def test_field_independence_expiration_date_failure(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "indep-exp-fail.db"))
    store = InMemoryArtifactStore()
    pdf = _pdf_with_policy_and_effective_date()
    job_uuid, _sha, _ = _seed_user_and_job(
        engine, store, idempotency_key="indep-exp-1", pdf=pdf
    )
    _execute_with_payload(
        engine,
        store,
        job_uuid,
        _saveable_payload(policy_number="POL-INDEP-EXP"),
        pdf=pdf,
    )

    outcomes: list[CandidatePersistenceOutcome] = []
    with UnitOfWork(engine) as uow:
        service = ExtractionJobService(
            uow.session,
            store,
            actor=_actor(),
            document_core_persistence_mode="shadow",
            candidate_persistence_mode="shadow",
        )
        monkeypatch.setattr(
            "core.application.candidate_persistence.extract_expiration_date_candidates",
            lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("exp boom")),
        )

        def capture(outcome):
            outcomes.append(outcome)

        service._emit_candidate_persistence_telemetry = capture  # type: ignore[method-assign]
        result = service.save_review_for_job(job_uuid, idempotency_key="indep-exp-save-1")
        uow.commit()

    assert result.success is True
    assert result.disposition == "saved"
    by_field = {o.field_name: o for o in outcomes}
    assert by_field[POLICY_NUMBER_FIELD].status == "persisted"
    assert by_field[EFFECTIVE_DATE_FIELD].status == "persisted"
    assert by_field[EXPIRATION_DATE_FIELD].status == "failed"
    assert by_field[EXPIRATION_DATE_FIELD].reason_code == "extractor_failed"

    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=POLICY_NUMBER_FIELD)
            .count()
            >= 1
        )
        assert (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=EFFECTIVE_DATE_FIELD)
            .count()
            >= 1
        )
        assert (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=EXPIRATION_DATE_FIELD)
            .count()
            == 0
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=POLICY_NUMBER_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=EFFECTIVE_DATE_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=EXPIRATION_DATE_EXTRACTOR_NAME,
            )
            .count()
            == 0
        )


def test_telemetry_identity_from_expiration_date_outcome():
    outcome = CandidatePersistenceOutcome(
        status="persisted",
        reason_code=None,
        candidate_count=2,
        valid_candidate_count=1,
        evidence_link_count=1,
        unresolved_evidence_count=0,
        duration_ms=4,
        field_name=EXPIRATION_DATE_FIELD,
        extractor_name=EXPIRATION_DATE_EXTRACTOR_NAME,
        extractor_version=EXPIRATION_DATE_EXTRACTOR_VERSION,
        configuration_fingerprint=EXPIRATION_DATE_CONFIGURATION_FINGERPRINT,
    )
    captured: dict = {}

    def fake_log_event(event_name, **kwargs):
        captured["event"] = event_name
        captured.update(kwargs)
        return {"event": event_name}

    import core.application.extraction_jobs as extraction_jobs

    previous = extraction_jobs.log_event
    extraction_jobs.log_event = fake_log_event
    try:
        ExtractionJobService._emit_candidate_persistence_telemetry(outcome)
    finally:
        extraction_jobs.log_event = previous

    metadata = captured["metadata"]
    assert metadata["field_name"] == EXPIRATION_DATE_FIELD
    assert metadata["extractor_name"] == EXPIRATION_DATE_EXTRACTOR_NAME
    assert metadata["extractor_version"] == EXPIRATION_DATE_EXTRACTOR_VERSION
    assert metadata["configuration_fingerprint"] == EXPIRATION_DATE_CONFIGURATION_FINGERPRINT
    forbidden = {
        "text",
        "filename",
        "expiration_date",
        "raw_value",
        "normalized_value",
        "snippet",
        "content",
    }
    assert forbidden.isdisjoint(metadata.keys())


def test_persist_insured_name_candidates_success(tmp_path):
    engine = init_db(str(tmp_path / "ins-success.db"))
    representation = _representation_with_words("Named", "Insured", "Jane", "Doe")

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-INS-OK")
        core = persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        assert core.status == "persisted"
        outcome = persist_insured_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.field_name == INSURED_NAME_FIELD
    assert outcome.extractor_name == INSURED_NAME_EXTRACTOR_NAME
    assert outcome.candidate_count >= 1
    assert outcome.valid_candidate_count >= 1
    assert outcome.evidence_link_count >= 1

    with UnitOfWork(engine) as uow:
        extractor_runs = (
            uow.session.query(PipelineComponentRun)
            .filter_by(component_type=COMPONENT_TYPE_FIELD_EXTRACTOR)
            .all()
        )
        assert len(extractor_runs) == 1
        assert extractor_runs[0].implementation_name == INSURED_NAME_EXTRACTOR_NAME
        assert extractor_runs[0].implementation_version == INSURED_NAME_EXTRACTOR_VERSION
        assert extractor_runs[0].config_fingerprint == INSURED_NAME_CONFIGURATION_FINGERPRINT

        candidates = uow.session.query(ExtractionCandidate).all()
        assert len(candidates) == outcome.candidate_count
        assert all(c.field_name == INSURED_NAME_FIELD for c in candidates)
        assert all(c.tenant_id == 1 for c in candidates)
        assert any(c.validation_status == "valid" for c in candidates)
        assert any(c.normalized_value == "jane doe" for c in candidates)

        evidence = uow.session.query(ExtractionCandidateEvidence).all()
        assert len(evidence) == outcome.evidence_link_count
        regions = {r.id: r for r in uow.session.query(DocumentRegion).all()}
        pages = {p.id: p for p in uow.session.query(DocumentPage).all()}
        for row in evidence:
            region = regions[row.region_id]
            page = pages[region.page_id]
            assert region.region_type == "word"
            assert row.page_number == page.page_number


def test_persist_insured_name_empty_still_writes_component_run(tmp_path):
    engine = init_db(str(tmp_path / "ins-empty.db"))
    representation = _representation_with_words("Policy", "Number", "ABC-12345")

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-INS-EMPTY")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        outcome = persist_insured_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.candidate_count == 0
    assert outcome.field_name == INSURED_NAME_FIELD
    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=INSURED_NAME_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=INSURED_NAME_FIELD)
            .count()
            == 0
        )


def test_persist_insured_name_invalid_too_short(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "ins-invalid.db"))
    representation = _representation_with_words("Named", "Insured", "Jane", "Doe")

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-INS-INV")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )

        def fake_extract(_representation):
            return (
                FieldCandidate(
                    field_name=INSURED_NAME_FIELD,
                    value="A",
                    producer_id="test",
                    evidence_refs=("page=1;word=0",),
                ),
                FieldCandidate(
                    field_name=INSURED_NAME_FIELD,
                    value="Jane Doe",
                    producer_id="test",
                    evidence_refs=("page=1;word=2", "page=1;word=3"),
                ),
            )

        monkeypatch.setattr(
            "core.application.candidate_persistence.extract_insured_name_candidates",
            fake_extract,
        )
        outcome = persist_insured_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.candidate_count >= 2
    with UnitOfWork(engine) as uow:
        rows = (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=INSURED_NAME_FIELD)
            .all()
        )
        statuses = {row.validation_status for row in rows}
        assert "valid" in statuses
        assert "invalid" in statuses
        invalid = [row for row in rows if row.validation_status == "invalid"]
        assert any(row.validation_reason_code == "too_short" for row in invalid)
        assert any(row.normalized_value == "jane doe" for row in rows)


def test_append_coexists_all_four_fields(tmp_path):
    engine = init_db(str(tmp_path / "four-idempotent.db"))
    first = _representation_with_words(
        "Policy",
        "Number",
        "FIRST-12345",
        "Effective",
        "Date",
        "01/15/2024",
        "Expiration",
        "Date",
        "01/15/2025",
        "Named",
        "Insured",
        "Alice",
        "Smith",
    )
    second = _representation_with_words(
        "Policy",
        "Number",
        "SECOND-99999",
        "Effective",
        "Date",
        "06/01/2025",
        "Expiration",
        "Date",
        "06/01/2026",
        "Named",
        "Insured",
        "Bob",
        "Jones",
    )

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-FOUR-IDEM")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_policy_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_effective_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_expiration_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_insured_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )

        second_core = persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        assert second_core.status == "persisted"
        persist_policy_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        persist_effective_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        persist_expiration_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        persist_insured_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        uow.commit()

    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(component_type=COMPONENT_TYPE_FIELD_EXTRACTOR)
            .count()
            == 8
        )
        pn_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=POLICY_NUMBER_FIELD)
            .all()
        ]
        ed_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=EFFECTIVE_DATE_FIELD)
            .all()
        ]
        exp_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=EXPIRATION_DATE_FIELD)
            .all()
        ]
        ins_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=INSURED_NAME_FIELD)
            .all()
        ]
        assert any("SECOND" in v for v in pn_values)
        assert any("FIRST" in v for v in pn_values)
        assert "2025-06-01" in ed_values
        assert "2024-01-15" in ed_values
        assert "2026-06-01" in exp_values
        assert "2025-01-15" in exp_values
        assert "bob jones" in ins_values
        assert "alice smith" in ins_values


def test_insured_name_unresolved_evidence_ref_skipped(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "ins-unresolved.db"))
    representation = _representation_with_words("Named", "Insured", "Jane", "Doe")

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-INS-UNRES")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )

        def fake_extract(_representation):
            return (
                FieldCandidate(
                    field_name=INSURED_NAME_FIELD,
                    value="Jane Doe",
                    producer_id="test",
                    evidence_refs=("page=1;word=0", "page=99;word=0", "not-a-ref"),
                ),
            )

        monkeypatch.setattr(
            "core.application.candidate_persistence.extract_insured_name_candidates",
            fake_extract,
        )
        outcome = persist_insured_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.candidate_count == 1
    assert outcome.unresolved_evidence_count == 2
    assert outcome.evidence_link_count == 1


def test_insured_name_tenant_mismatch_refuses_rows(tmp_path):
    engine = init_db(str(tmp_path / "ins-tenant.db"))
    representation = _representation_with_words("Named", "Insured", "Jane", "Doe")

    with UnitOfWork(engine) as uow:
        policy = _policy(policy_number="POL-INS-TENANT")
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
            tenant_id=2,
            correlation_id="ins-tenant",
            document_sha256=document.sha256,
            status="succeeded",
            document_id=document.id,
            policy_id=policy.id,
            started_at=datetime.utcnow(),
        )
        uow.session.add(run)
        uow.session.flush()
        outcome = persist_insured_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "failed"
    assert outcome.reason_code == "tenant_mismatch"
    assert outcome.field_name == INSURED_NAME_FIELD
    with UnitOfWork(engine) as uow:
        assert uow.session.query(ExtractionCandidate).count() == 0


def test_field_independence_insured_name_failure(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "indep-ins-fail.db"))
    store = InMemoryArtifactStore()
    pdf = _pdf_with_policy_and_effective_date()
    job_uuid, _sha, _ = _seed_user_and_job(
        engine, store, idempotency_key="indep-ins-1", pdf=pdf
    )
    _execute_with_payload(
        engine,
        store,
        job_uuid,
        _saveable_payload(policy_number="POL-INDEP-INS"),
        pdf=pdf,
    )

    outcomes: list[CandidatePersistenceOutcome] = []
    with UnitOfWork(engine) as uow:
        service = ExtractionJobService(
            uow.session,
            store,
            actor=_actor(),
            document_core_persistence_mode="shadow",
            candidate_persistence_mode="shadow",
        )
        monkeypatch.setattr(
            "core.application.candidate_persistence.extract_insured_name_candidates",
            lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("ins boom")),
        )

        def capture(outcome):
            outcomes.append(outcome)

        service._emit_candidate_persistence_telemetry = capture  # type: ignore[method-assign]
        result = service.save_review_for_job(job_uuid, idempotency_key="indep-ins-save-1")
        uow.commit()

    assert result.success is True
    assert result.disposition == "saved"
    by_field = {o.field_name: o for o in outcomes}
    assert by_field[POLICY_NUMBER_FIELD].status == "persisted"
    assert by_field[EFFECTIVE_DATE_FIELD].status == "persisted"
    assert by_field[EXPIRATION_DATE_FIELD].status == "persisted"
    assert by_field[INSURED_NAME_FIELD].status == "failed"
    assert by_field[INSURED_NAME_FIELD].reason_code == "extractor_failed"

    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=POLICY_NUMBER_FIELD)
            .count()
            >= 1
        )
        assert (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=EFFECTIVE_DATE_FIELD)
            .count()
            >= 1
        )
        assert (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=INSURED_NAME_FIELD)
            .count()
            == 0
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=POLICY_NUMBER_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=EFFECTIVE_DATE_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=EXPIRATION_DATE_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=INSURED_NAME_EXTRACTOR_NAME,
            )
            .count()
            == 0
        )


def test_telemetry_identity_from_insured_name_outcome():
    outcome = CandidatePersistenceOutcome(
        status="persisted",
        reason_code=None,
        candidate_count=2,
        valid_candidate_count=1,
        evidence_link_count=1,
        unresolved_evidence_count=0,
        duration_ms=4,
        field_name=INSURED_NAME_FIELD,
        extractor_name=INSURED_NAME_EXTRACTOR_NAME,
        extractor_version=INSURED_NAME_EXTRACTOR_VERSION,
        configuration_fingerprint=INSURED_NAME_CONFIGURATION_FINGERPRINT,
    )
    captured: dict = {}

    def fake_log_event(event_name, **kwargs):
        captured["event"] = event_name
        captured.update(kwargs)
        return {"event": event_name}

    import core.application.extraction_jobs as extraction_jobs

    previous = extraction_jobs.log_event
    extraction_jobs.log_event = fake_log_event
    try:
        ExtractionJobService._emit_candidate_persistence_telemetry(outcome)
    finally:
        extraction_jobs.log_event = previous

    metadata = captured["metadata"]
    assert metadata["field_name"] == INSURED_NAME_FIELD
    assert metadata["extractor_name"] == INSURED_NAME_EXTRACTOR_NAME
    assert metadata["extractor_version"] == INSURED_NAME_EXTRACTOR_VERSION
    assert metadata["configuration_fingerprint"] == INSURED_NAME_CONFIGURATION_FINGERPRINT
    forbidden = {
        "text",
        "filename",
        "insured_name",
        "raw_value",
        "normalized_value",
        "snippet",
        "content",
    }
    assert forbidden.isdisjoint(metadata.keys())


def test_persist_carrier_name_candidates_success(tmp_path):
    engine = init_db(str(tmp_path / "car-success.db"))
    representation = _representation_with_words("Carrier", "Name", "Progressive")

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-CAR-OK")
        core = persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        assert core.status == "persisted"
        outcome = persist_carrier_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.field_name == CARRIER_NAME_FIELD
    assert outcome.extractor_name == CARRIER_NAME_EXTRACTOR_NAME
    assert outcome.candidate_count >= 1
    assert outcome.valid_candidate_count >= 1
    assert outcome.evidence_link_count >= 1

    with UnitOfWork(engine) as uow:
        extractor_runs = (
            uow.session.query(PipelineComponentRun)
            .filter_by(component_type=COMPONENT_TYPE_FIELD_EXTRACTOR)
            .all()
        )
        assert len(extractor_runs) == 1
        assert extractor_runs[0].implementation_name == CARRIER_NAME_EXTRACTOR_NAME
        assert extractor_runs[0].implementation_version == CARRIER_NAME_EXTRACTOR_VERSION
        assert extractor_runs[0].config_fingerprint == CARRIER_NAME_CONFIGURATION_FINGERPRINT

        candidates = uow.session.query(ExtractionCandidate).all()
        assert len(candidates) == outcome.candidate_count
        assert all(c.field_name == CARRIER_NAME_FIELD for c in candidates)
        assert all(c.tenant_id == 1 for c in candidates)
        assert any(c.validation_status == "valid" for c in candidates)
        assert any(c.normalized_value == "progressive" for c in candidates)

        evidence = uow.session.query(ExtractionCandidateEvidence).all()
        assert len(evidence) == outcome.evidence_link_count
        regions = {r.id: r for r in uow.session.query(DocumentRegion).all()}
        pages = {p.id: p for p in uow.session.query(DocumentPage).all()}
        for row in evidence:
            region = regions[row.region_id]
            page = pages[region.page_id]
            assert region.region_type == "word"
            assert row.page_number == page.page_number


def test_persist_carrier_name_empty_still_writes_component_run(tmp_path):
    engine = init_db(str(tmp_path / "car-empty.db"))
    representation = _representation_with_words("Policy", "Number", "ABC-12345")

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-CAR-EMPTY")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        outcome = persist_carrier_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.candidate_count == 0
    assert outcome.field_name == CARRIER_NAME_FIELD
    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=CARRIER_NAME_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=CARRIER_NAME_FIELD)
            .count()
            == 0
        )


def test_persist_carrier_name_invalid_too_short(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "car-invalid.db"))
    representation = _representation_with_words("Carrier", "Name", "Progressive")

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-CAR-INV")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )

        def fake_extract(_representation):
            return (
                FieldCandidate(
                    field_name=CARRIER_NAME_FIELD,
                    value="A",
                    producer_id="test",
                    evidence_refs=("page=1;word=0",),
                ),
                FieldCandidate(
                    field_name=CARRIER_NAME_FIELD,
                    value="Progressive",
                    producer_id="test",
                    evidence_refs=("page=1;word=2",),
                ),
            )

        monkeypatch.setattr(
            "core.application.candidate_persistence.extract_carrier_name_candidates",
            fake_extract,
        )
        outcome = persist_carrier_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.candidate_count >= 2
    with UnitOfWork(engine) as uow:
        rows = (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=CARRIER_NAME_FIELD)
            .all()
        )
        statuses = {row.validation_status for row in rows}
        assert "valid" in statuses
        assert "invalid" in statuses
        invalid = [row for row in rows if row.validation_status == "invalid"]
        assert any(row.validation_reason_code == "too_short" for row in invalid)
        assert any(row.normalized_value == "progressive" for row in rows)


def test_append_coexists_all_five_fields(tmp_path):
    engine = init_db(str(tmp_path / "five-idempotent.db"))
    first = _representation_with_words(
        "Policy",
        "Number",
        "FIRST-12345",
        "Effective",
        "Date",
        "01/15/2024",
        "Expiration",
        "Date",
        "01/15/2025",
        "Named",
        "Insured",
        "Alice",
        "Smith",
        "Carrier",
        "Name",
        "Progressive",
    )
    second = _representation_with_words(
        "Policy",
        "Number",
        "SECOND-99999",
        "Effective",
        "Date",
        "06/01/2025",
        "Expiration",
        "Date",
        "06/01/2026",
        "Named",
        "Insured",
        "Bob",
        "Jones",
        "Carrier",
        "Name",
        "Geico",
    )

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-FIVE-IDEM")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_policy_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_effective_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_expiration_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_insured_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_carrier_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )

        second_core = persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        assert second_core.status == "persisted"
        persist_policy_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        persist_effective_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        persist_expiration_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        persist_insured_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        persist_carrier_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        uow.commit()

    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(component_type=COMPONENT_TYPE_FIELD_EXTRACTOR)
            .count()
            == 10
        )
        pn_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=POLICY_NUMBER_FIELD)
            .all()
        ]
        ed_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=EFFECTIVE_DATE_FIELD)
            .all()
        ]
        exp_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=EXPIRATION_DATE_FIELD)
            .all()
        ]
        ins_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=INSURED_NAME_FIELD)
            .all()
        ]
        car_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=CARRIER_NAME_FIELD)
            .all()
        ]
        assert any("SECOND" in v for v in pn_values)
        assert any("FIRST" in v for v in pn_values)
        assert "2025-06-01" in ed_values
        assert "2024-01-15" in ed_values
        assert "2026-06-01" in exp_values
        assert "2025-01-15" in exp_values
        assert "bob jones" in ins_values
        assert "alice smith" in ins_values
        assert "geico" in car_values
        assert "progressive" in car_values


def test_carrier_name_unresolved_evidence_ref_skipped(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "car-unresolved.db"))
    representation = _representation_with_words("Carrier", "Name", "Progressive")

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-CAR-UNRES")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )

        def fake_extract(_representation):
            return (
                FieldCandidate(
                    field_name=CARRIER_NAME_FIELD,
                    value="Progressive",
                    producer_id="test",
                    evidence_refs=("page=1;word=0", "page=99;word=0", "not-a-ref"),
                ),
            )

        monkeypatch.setattr(
            "core.application.candidate_persistence.extract_carrier_name_candidates",
            fake_extract,
        )
        outcome = persist_carrier_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.candidate_count == 1
    assert outcome.unresolved_evidence_count == 2
    assert outcome.evidence_link_count == 1


def test_carrier_name_tenant_mismatch_refuses_rows(tmp_path):
    engine = init_db(str(tmp_path / "car-tenant.db"))
    representation = _representation_with_words("Carrier", "Name", "Progressive")

    with UnitOfWork(engine) as uow:
        policy = _policy(policy_number="POL-CAR-TENANT")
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
            correlation_id="car-tenant",
            document_sha256=document.sha256,
            status="succeeded",
            document_id=document.id,
            policy_id=policy.id,
            started_at=datetime.utcnow(),
        )
        uow.session.add(run)
        uow.session.flush()
        outcome = persist_carrier_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "failed"
    assert outcome.reason_code == "tenant_mismatch"
    assert outcome.field_name == CARRIER_NAME_FIELD
    with UnitOfWork(engine) as uow:
        assert uow.session.query(ExtractionCandidate).count() == 0


def test_field_independence_carrier_name_failure(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "indep-car-fail.db"))
    store = InMemoryArtifactStore()
    pdf = _pdf_with_policy_and_effective_date()
    job_uuid, _sha, _ = _seed_user_and_job(
        engine, store, idempotency_key="indep-car-1", pdf=pdf
    )
    _execute_with_payload(
        engine,
        store,
        job_uuid,
        _saveable_payload(policy_number="POL-INDEP-CAR"),
        pdf=pdf,
    )

    outcomes: list[CandidatePersistenceOutcome] = []
    with UnitOfWork(engine) as uow:
        service = ExtractionJobService(
            uow.session,
            store,
            actor=_actor(),
            document_core_persistence_mode="shadow",
            candidate_persistence_mode="shadow",
        )
        monkeypatch.setattr(
            "core.application.candidate_persistence.extract_carrier_name_candidates",
            lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("car boom")),
        )

        def capture(outcome):
            outcomes.append(outcome)

        service._emit_candidate_persistence_telemetry = capture  # type: ignore[method-assign]
        result = service.save_review_for_job(job_uuid, idempotency_key="indep-car-save-1")
        uow.commit()

    assert result.success is True
    assert result.disposition == "saved"
    by_field = {o.field_name: o for o in outcomes}
    assert by_field[POLICY_NUMBER_FIELD].status == "persisted"
    assert by_field[EFFECTIVE_DATE_FIELD].status == "persisted"
    assert by_field[EXPIRATION_DATE_FIELD].status == "persisted"
    assert by_field[INSURED_NAME_FIELD].status == "persisted"
    assert by_field[CARRIER_NAME_FIELD].status == "failed"
    assert by_field[CARRIER_NAME_FIELD].reason_code == "extractor_failed"

    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=POLICY_NUMBER_FIELD)
            .count()
            >= 1
        )
        assert (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=EFFECTIVE_DATE_FIELD)
            .count()
            >= 1
        )
        assert (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=CARRIER_NAME_FIELD)
            .count()
            == 0
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=POLICY_NUMBER_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=EFFECTIVE_DATE_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=EXPIRATION_DATE_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=INSURED_NAME_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=CARRIER_NAME_EXTRACTOR_NAME,
            )
            .count()
            == 0
        )


def test_telemetry_identity_from_carrier_name_outcome():
    outcome = CandidatePersistenceOutcome(
        status="persisted",
        reason_code=None,
        candidate_count=2,
        valid_candidate_count=1,
        evidence_link_count=1,
        unresolved_evidence_count=0,
        duration_ms=4,
        field_name=CARRIER_NAME_FIELD,
        extractor_name=CARRIER_NAME_EXTRACTOR_NAME,
        extractor_version=CARRIER_NAME_EXTRACTOR_VERSION,
        configuration_fingerprint=CARRIER_NAME_CONFIGURATION_FINGERPRINT,
    )
    captured: dict = {}

    def fake_log_event(event_name, **kwargs):
        captured["event"] = event_name
        captured.update(kwargs)
        return {"event": event_name}

    import core.application.extraction_jobs as extraction_jobs

    previous = extraction_jobs.log_event
    extraction_jobs.log_event = fake_log_event
    try:
        ExtractionJobService._emit_candidate_persistence_telemetry(outcome)
    finally:
        extraction_jobs.log_event = previous

    metadata = captured["metadata"]
    assert metadata["field_name"] == CARRIER_NAME_FIELD
    assert metadata["extractor_name"] == CARRIER_NAME_EXTRACTOR_NAME
    assert metadata["extractor_version"] == CARRIER_NAME_EXTRACTOR_VERSION
    assert metadata["configuration_fingerprint"] == CARRIER_NAME_CONFIGURATION_FINGERPRINT
    forbidden = {
        "text",
        "filename",
        "carrier_name",
        "raw_value",
        "normalized_value",
        "snippet",
        "content",
    }
    assert forbidden.isdisjoint(metadata.keys())


def test_persist_underwriter_name_candidates_success(tmp_path):
    engine = init_db(str(tmp_path / "uw-success.db"))
    representation = _representation_with_words(
        "Underwritten", "by", "United", "Financial", "Casualty", "Company"
    )

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-UW-OK")
        core = persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        assert core.status == "persisted"
        outcome = persist_underwriter_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.field_name == UNDERWRITER_NAME_FIELD
    assert outcome.extractor_name == UNDERWRITER_NAME_EXTRACTOR_NAME
    assert outcome.candidate_count >= 1
    assert outcome.valid_candidate_count >= 1
    assert outcome.evidence_link_count >= 1

    with UnitOfWork(engine) as uow:
        extractor_runs = (
            uow.session.query(PipelineComponentRun)
            .filter_by(component_type=COMPONENT_TYPE_FIELD_EXTRACTOR)
            .all()
        )
        assert len(extractor_runs) == 1
        assert extractor_runs[0].implementation_name == UNDERWRITER_NAME_EXTRACTOR_NAME
        assert extractor_runs[0].implementation_version == UNDERWRITER_NAME_EXTRACTOR_VERSION
        assert (
            extractor_runs[0].config_fingerprint == UNDERWRITER_NAME_CONFIGURATION_FINGERPRINT
        )

        candidates = uow.session.query(ExtractionCandidate).all()
        assert len(candidates) == outcome.candidate_count
        assert all(c.field_name == UNDERWRITER_NAME_FIELD for c in candidates)
        assert all(c.tenant_id == 1 for c in candidates)
        assert any(c.validation_status == "valid" for c in candidates)
        assert any(
            c.normalized_value == "united financial casualty company" for c in candidates
        )

        evidence = uow.session.query(ExtractionCandidateEvidence).all()
        assert len(evidence) == outcome.evidence_link_count
        regions = {r.id: r for r in uow.session.query(DocumentRegion).all()}
        pages = {p.id: p for p in uow.session.query(DocumentPage).all()}
        for row in evidence:
            region = regions[row.region_id]
            page = pages[region.page_id]
            assert region.region_type == "word"
            assert row.page_number == page.page_number


def test_persist_underwriter_name_empty_still_writes_component_run(tmp_path):
    engine = init_db(str(tmp_path / "uw-empty.db"))
    representation = _representation_with_words("Policy", "Number", "ABC-12345")

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-UW-EMPTY")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        outcome = persist_underwriter_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.candidate_count == 0
    assert outcome.field_name == UNDERWRITER_NAME_FIELD
    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=UNDERWRITER_NAME_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=UNDERWRITER_NAME_FIELD)
            .count()
            == 0
        )


def test_persist_underwriter_name_invalid_too_short(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "uw-invalid.db"))
    representation = _representation_with_words(
        "Underwritten", "by", "United", "Financial", "Casualty", "Company"
    )

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-UW-INV")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )

        def fake_extract(_representation):
            return (
                FieldCandidate(
                    field_name=UNDERWRITER_NAME_FIELD,
                    value="A",
                    producer_id="test",
                    evidence_refs=("page=1;word=0",),
                ),
                FieldCandidate(
                    field_name=UNDERWRITER_NAME_FIELD,
                    value="United Financial Casualty Company",
                    producer_id="test",
                    evidence_refs=("page=1;word=2",),
                ),
            )

        monkeypatch.setattr(
            "core.application.candidate_persistence.extract_underwriter_name_candidates",
            fake_extract,
        )
        outcome = persist_underwriter_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.candidate_count >= 2
    with UnitOfWork(engine) as uow:
        rows = (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=UNDERWRITER_NAME_FIELD)
            .all()
        )
        statuses = {row.validation_status for row in rows}
        assert "valid" in statuses
        assert "invalid" in statuses
        invalid = [row for row in rows if row.validation_status == "invalid"]
        assert any(row.validation_reason_code == "too_short" for row in invalid)
        assert any(
            row.normalized_value == "united financial casualty company" for row in rows
        )


def test_append_coexists_all_six_fields(tmp_path):
    engine = init_db(str(tmp_path / "six-idempotent.db"))
    # Compact underwriter labels keep the shared _word_page fixture within 0..1 bounds
    # (max 18 tokens); success-path tests use the longer Underwritten-by phrase.
    first = _representation_with_words(
        "Policy",
        "Number",
        "FIRST-12345",
        "Effective",
        "Date",
        "01/15/2024",
        "Expiration",
        "Date",
        "01/15/2025",
        "Named",
        "Insured",
        "Alice",
        "Smith",
        "Carrier",
        "Name",
        "Progressive",
        "Underwriter",
        "UFCC",
    )
    second = _representation_with_words(
        "Policy",
        "Number",
        "SECOND-99999",
        "Effective",
        "Date",
        "06/01/2025",
        "Expiration",
        "Date",
        "06/01/2026",
        "Named",
        "Insured",
        "Bob",
        "Jones",
        "Carrier",
        "Name",
        "Geico",
        "Underwriter",
        "MMIC",
    )

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-SIX-IDEM")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_policy_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_effective_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_expiration_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_insured_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_carrier_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_underwriter_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )

        second_core = persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        assert second_core.status == "persisted"
        persist_policy_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        persist_effective_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        persist_expiration_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        persist_insured_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        persist_carrier_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        persist_underwriter_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        uow.commit()

    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(component_type=COMPONENT_TYPE_FIELD_EXTRACTOR)
            .count()
            == 12
        )
        pn_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=POLICY_NUMBER_FIELD)
            .all()
        ]
        ed_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=EFFECTIVE_DATE_FIELD)
            .all()
        ]
        exp_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=EXPIRATION_DATE_FIELD)
            .all()
        ]
        ins_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=INSURED_NAME_FIELD)
            .all()
        ]
        car_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=CARRIER_NAME_FIELD)
            .all()
        ]
        uw_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=UNDERWRITER_NAME_FIELD)
            .all()
        ]
        assert any("SECOND" in v for v in pn_values)
        assert any("FIRST" in v for v in pn_values)
        assert "2025-06-01" in ed_values
        assert "2024-01-15" in ed_values
        assert "2026-06-01" in exp_values
        assert "2025-01-15" in exp_values
        assert "bob jones" in ins_values
        assert "alice smith" in ins_values
        assert "geico" in car_values
        assert "progressive" in car_values
        assert "mmic" in uw_values
        assert "ufcc" in uw_values


def test_underwriter_name_unresolved_evidence_ref_skipped(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "uw-unresolved.db"))
    representation = _representation_with_words(
        "Underwritten", "by", "United", "Financial", "Casualty", "Company"
    )

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-UW-UNRES")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )

        def fake_extract(_representation):
            return (
                FieldCandidate(
                    field_name=UNDERWRITER_NAME_FIELD,
                    value="United Financial Casualty Company",
                    producer_id="test",
                    evidence_refs=("page=1;word=0", "page=99;word=0", "not-a-ref"),
                ),
            )

        monkeypatch.setattr(
            "core.application.candidate_persistence.extract_underwriter_name_candidates",
            fake_extract,
        )
        outcome = persist_underwriter_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.candidate_count == 1
    assert outcome.unresolved_evidence_count == 2
    assert outcome.evidence_link_count == 1


def test_underwriter_name_tenant_mismatch_refuses_rows(tmp_path):
    engine = init_db(str(tmp_path / "uw-tenant.db"))
    representation = _representation_with_words(
        "Underwritten", "by", "United", "Financial", "Casualty", "Company"
    )

    with UnitOfWork(engine) as uow:
        policy = _policy(policy_number="POL-UW-TENANT")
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
            tenant_id=2,
            correlation_id="uw-tenant",
            document_sha256=document.sha256,
            status="succeeded",
            document_id=document.id,
            policy_id=policy.id,
            started_at=datetime.utcnow(),
        )
        uow.session.add(run)
        uow.session.flush()
        outcome = persist_underwriter_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "failed"
    assert outcome.reason_code == "tenant_mismatch"
    assert outcome.field_name == UNDERWRITER_NAME_FIELD
    with UnitOfWork(engine) as uow:
        assert uow.session.query(ExtractionCandidate).count() == 0


def test_field_independence_underwriter_name_failure(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "indep-uw-fail.db"))
    store = InMemoryArtifactStore()
    pdf = _pdf_with_policy_and_effective_date()
    job_uuid, _sha, _ = _seed_user_and_job(
        engine, store, idempotency_key="indep-uw-1", pdf=pdf
    )
    _execute_with_payload(
        engine,
        store,
        job_uuid,
        _saveable_payload(policy_number="POL-INDEP-UW"),
        pdf=pdf,
    )

    outcomes: list[CandidatePersistenceOutcome] = []
    with UnitOfWork(engine) as uow:
        service = ExtractionJobService(
            uow.session,
            store,
            actor=_actor(),
            document_core_persistence_mode="shadow",
            candidate_persistence_mode="shadow",
        )
        monkeypatch.setattr(
            "core.application.candidate_persistence.extract_underwriter_name_candidates",
            lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("uw boom")),
        )

        def capture(outcome):
            outcomes.append(outcome)

        service._emit_candidate_persistence_telemetry = capture  # type: ignore[method-assign]
        result = service.save_review_for_job(job_uuid, idempotency_key="indep-uw-save-1")
        uow.commit()

    assert result.success is True
    assert result.disposition == "saved"
    by_field = {o.field_name: o for o in outcomes}
    assert by_field[POLICY_NUMBER_FIELD].status == "persisted"
    assert by_field[EFFECTIVE_DATE_FIELD].status == "persisted"
    assert by_field[EXPIRATION_DATE_FIELD].status == "persisted"
    assert by_field[INSURED_NAME_FIELD].status == "persisted"
    assert by_field[CARRIER_NAME_FIELD].status == "persisted"
    assert by_field[UNDERWRITER_NAME_FIELD].status == "failed"
    assert by_field[UNDERWRITER_NAME_FIELD].reason_code == "extractor_failed"

    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=POLICY_NUMBER_FIELD)
            .count()
            >= 1
        )
        assert (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=EFFECTIVE_DATE_FIELD)
            .count()
            >= 1
        )
        assert (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=UNDERWRITER_NAME_FIELD)
            .count()
            == 0
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=POLICY_NUMBER_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=EFFECTIVE_DATE_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=EXPIRATION_DATE_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=INSURED_NAME_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=CARRIER_NAME_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=UNDERWRITER_NAME_EXTRACTOR_NAME,
            )
            .count()
            == 0
        )


def test_telemetry_identity_from_underwriter_name_outcome():
    outcome = CandidatePersistenceOutcome(
        status="persisted",
        reason_code=None,
        candidate_count=2,
        valid_candidate_count=1,
        evidence_link_count=1,
        unresolved_evidence_count=0,
        duration_ms=4,
        field_name=UNDERWRITER_NAME_FIELD,
        extractor_name=UNDERWRITER_NAME_EXTRACTOR_NAME,
        extractor_version=UNDERWRITER_NAME_EXTRACTOR_VERSION,
        configuration_fingerprint=UNDERWRITER_NAME_CONFIGURATION_FINGERPRINT,
    )
    captured: dict = {}

    def fake_log_event(event_name, **kwargs):
        captured["event"] = event_name
        captured.update(kwargs)
        return {"event": event_name}

    import core.application.extraction_jobs as extraction_jobs

    previous = extraction_jobs.log_event
    extraction_jobs.log_event = fake_log_event
    try:
        ExtractionJobService._emit_candidate_persistence_telemetry(outcome)
    finally:
        extraction_jobs.log_event = previous

    metadata = captured["metadata"]
    assert metadata["field_name"] == UNDERWRITER_NAME_FIELD
    assert metadata["extractor_name"] == UNDERWRITER_NAME_EXTRACTOR_NAME
    assert metadata["extractor_version"] == UNDERWRITER_NAME_EXTRACTOR_VERSION
    assert (
        metadata["configuration_fingerprint"] == UNDERWRITER_NAME_CONFIGURATION_FINGERPRINT
    )
    forbidden = {
        "text",
        "filename",
        "underwriter_name",
        "raw_value",
        "normalized_value",
        "snippet",
        "content",
    }
    assert forbidden.isdisjoint(metadata.keys())


def test_persist_naic_number_candidates_success(tmp_path):
    engine = init_db(str(tmp_path / "naic-success.db"))
    representation = _representation_with_words("NAIC", "Number", "24260")

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-NAIC-OK")
        core = persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        assert core.status == "persisted"
        outcome = persist_naic_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.field_name == NAIC_NUMBER_FIELD
    assert outcome.extractor_name == NAIC_NUMBER_EXTRACTOR_NAME
    assert outcome.candidate_count >= 1
    assert outcome.valid_candidate_count >= 1
    assert outcome.evidence_link_count >= 1

    with UnitOfWork(engine) as uow:
        extractor_runs = (
            uow.session.query(PipelineComponentRun)
            .filter_by(component_type=COMPONENT_TYPE_FIELD_EXTRACTOR)
            .all()
        )
        assert len(extractor_runs) == 1
        assert extractor_runs[0].implementation_name == NAIC_NUMBER_EXTRACTOR_NAME
        assert extractor_runs[0].implementation_version == NAIC_NUMBER_EXTRACTOR_VERSION
        assert (
            extractor_runs[0].config_fingerprint == NAIC_NUMBER_CONFIGURATION_FINGERPRINT
        )

        candidates = uow.session.query(ExtractionCandidate).all()
        assert len(candidates) == outcome.candidate_count
        assert all(c.field_name == NAIC_NUMBER_FIELD for c in candidates)
        assert all(c.tenant_id == 1 for c in candidates)
        assert any(c.validation_status == "valid" for c in candidates)
        assert any(c.normalized_value == "24260" for c in candidates)

        evidence = uow.session.query(ExtractionCandidateEvidence).all()
        assert len(evidence) == outcome.evidence_link_count
        regions = {r.id: r for r in uow.session.query(DocumentRegion).all()}
        pages = {p.id: p for p in uow.session.query(DocumentPage).all()}
        for row in evidence:
            region = regions[row.region_id]
            page = pages[region.page_id]
            assert region.region_type == "word"
            assert row.page_number == page.page_number

    # Leading zeros preserved (separate representation; same writer path).
    leading = _representation_with_words("NAIC", "Number", "01234")
    with UnitOfWork(engine) as uow:
        document = uow.session.query(Document).one()
        run = uow.session.query(ExtractionRun).one()
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=leading,
        )
        leading_outcome = persist_naic_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=leading,
        )
        uow.commit()
    assert leading_outcome.status == "persisted"
    with UnitOfWork(engine) as uow:
        leading_rows = (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=NAIC_NUMBER_FIELD)
            .all()
        )
        assert any(c.normalized_value == "01234" for c in leading_rows)


def test_persist_naic_number_empty_still_writes_component_run(tmp_path):
    engine = init_db(str(tmp_path / "naic-empty.db"))
    representation = _representation_with_words("Policy", "Number", "ABC-12345")

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-NAIC-EMPTY")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        outcome = persist_naic_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.candidate_count == 0
    assert outcome.field_name == NAIC_NUMBER_FIELD
    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=NAIC_NUMBER_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=NAIC_NUMBER_FIELD)
            .count()
            == 0
        )


def test_persist_naic_number_invalid_wrong_length_and_characters(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "naic-invalid.db"))
    representation = _representation_with_words("NAIC", "Number", "24260")

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-NAIC-INV")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )

        def fake_extract(_representation):
            return (
                FieldCandidate(
                    field_name=NAIC_NUMBER_FIELD,
                    value="1234",
                    producer_id="test",
                    evidence_refs=("page=1;word=0",),
                ),
                FieldCandidate(
                    field_name=NAIC_NUMBER_FIELD,
                    value="ABCDE",
                    producer_id="test",
                    evidence_refs=("page=1;word=1",),
                ),
                FieldCandidate(
                    field_name=NAIC_NUMBER_FIELD,
                    value="24260",
                    producer_id="test",
                    evidence_refs=("page=1;word=2",),
                ),
            )

        monkeypatch.setattr(
            "core.application.candidate_persistence.extract_naic_number_candidates",
            fake_extract,
        )
        outcome = persist_naic_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.candidate_count >= 3
    with UnitOfWork(engine) as uow:
        rows = (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=NAIC_NUMBER_FIELD)
            .all()
        )
        statuses = {row.validation_status for row in rows}
        assert "valid" in statuses
        assert "invalid" in statuses
        invalid = [row for row in rows if row.validation_status == "invalid"]
        assert any(row.validation_reason_code == "wrong_length" for row in invalid)
        assert any(row.validation_reason_code == "invalid_characters" for row in invalid)
        assert any(row.normalized_value == "24260" for row in rows)


def test_append_coexists_all_seven_fields(tmp_path):
    engine = init_db(str(tmp_path / "seven-idempotent.db"))
    # Compact labels keep the shared _word_page fixture within 0..1 bounds (max 18 tokens).
    first = _representation_with_words(
        "Policy",
        "Number",
        "FIRST-12345",
        "Effective",
        "Date",
        "01/15/2024",
        "Expiration",
        "Date",
        "01/15/2025",
        "Named",
        "Insured",
        "Alice",
        "Carrier",
        "Progressive",
        "Underwriter",
        "UFCC",
        "NAIC",
        "24260",
    )
    second = _representation_with_words(
        "Policy",
        "Number",
        "SECOND-99999",
        "Effective",
        "Date",
        "06/01/2025",
        "Expiration",
        "Date",
        "06/01/2026",
        "Named",
        "Insured",
        "Bob",
        "Carrier",
        "Geico",
        "Underwriter",
        "MMIC",
        "NAIC",
        "01234",
    )

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-SEVEN-IDEM")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_policy_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_effective_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_expiration_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_insured_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_carrier_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_underwriter_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_naic_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )

        second_core = persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        assert second_core.status == "persisted"
        persist_policy_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        persist_effective_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        persist_expiration_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        persist_insured_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        persist_carrier_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        persist_underwriter_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        persist_naic_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        uow.commit()

    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(component_type=COMPONENT_TYPE_FIELD_EXTRACTOR)
            .count()
            == 14
        )
        pn_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=POLICY_NUMBER_FIELD)
            .all()
        ]
        ed_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=EFFECTIVE_DATE_FIELD)
            .all()
        ]
        exp_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=EXPIRATION_DATE_FIELD)
            .all()
        ]
        ins_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=INSURED_NAME_FIELD)
            .all()
        ]
        car_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=CARRIER_NAME_FIELD)
            .all()
        ]
        uw_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=UNDERWRITER_NAME_FIELD)
            .all()
        ]
        naic_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=NAIC_NUMBER_FIELD)
            .all()
        ]
        assert any("SECOND" in v for v in pn_values)
        assert any("FIRST" in v for v in pn_values)
        assert "2025-06-01" in ed_values
        assert "2024-01-15" in ed_values
        assert "2026-06-01" in exp_values
        assert "2025-01-15" in exp_values
        assert "bob" in ins_values
        assert "alice" in ins_values
        assert "geico" in car_values
        assert "progressive" in car_values
        assert "mmic" in uw_values
        assert "ufcc" in uw_values
        assert "01234" in naic_values
        assert "24260" in naic_values


def test_naic_number_unresolved_evidence_ref_skipped(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "naic-unresolved.db"))
    representation = _representation_with_words("NAIC", "Number", "24260")

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-NAIC-UNRES")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )

        def fake_extract(_representation):
            return (
                FieldCandidate(
                    field_name=NAIC_NUMBER_FIELD,
                    value="24260",
                    producer_id="test",
                    evidence_refs=("page=1;word=0", "page=99;word=0", "not-a-ref"),
                ),
            )

        monkeypatch.setattr(
            "core.application.candidate_persistence.extract_naic_number_candidates",
            fake_extract,
        )
        outcome = persist_naic_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.candidate_count == 1
    assert outcome.unresolved_evidence_count == 2
    assert outcome.evidence_link_count == 1


def test_naic_number_tenant_mismatch_refuses_rows(tmp_path):
    engine = init_db(str(tmp_path / "naic-tenant.db"))
    representation = _representation_with_words("NAIC", "Number", "24260")

    with UnitOfWork(engine) as uow:
        policy = _policy(policy_number="POL-NAIC-TENANT")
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
            tenant_id=2,
            correlation_id="naic-tenant",
            document_sha256=document.sha256,
            status="succeeded",
            document_id=document.id,
            policy_id=policy.id,
            started_at=datetime.utcnow(),
        )
        uow.session.add(run)
        uow.session.flush()
        outcome = persist_naic_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "failed"
    assert outcome.reason_code == "tenant_mismatch"
    assert outcome.field_name == NAIC_NUMBER_FIELD
    with UnitOfWork(engine) as uow:
        assert uow.session.query(ExtractionCandidate).count() == 0


def test_field_independence_naic_number_failure(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "indep-naic-fail.db"))
    store = InMemoryArtifactStore()
    pdf = _pdf_with_policy_and_effective_date()
    job_uuid, _sha, _ = _seed_user_and_job(
        engine, store, idempotency_key="indep-naic-1", pdf=pdf
    )
    _execute_with_payload(
        engine,
        store,
        job_uuid,
        _saveable_payload(policy_number="POL-INDEP-NAIC"),
        pdf=pdf,
    )

    outcomes: list[CandidatePersistenceOutcome] = []
    with UnitOfWork(engine) as uow:
        service = ExtractionJobService(
            uow.session,
            store,
            actor=_actor(),
            document_core_persistence_mode="shadow",
            candidate_persistence_mode="shadow",
        )
        monkeypatch.setattr(
            "core.application.candidate_persistence.extract_naic_number_candidates",
            lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("naic boom")),
        )

        def capture(outcome):
            outcomes.append(outcome)

        service._emit_candidate_persistence_telemetry = capture  # type: ignore[method-assign]
        result = service.save_review_for_job(job_uuid, idempotency_key="indep-naic-save-1")
        uow.commit()

    assert result.success is True
    assert result.disposition == "saved"
    by_field = {o.field_name: o for o in outcomes}
    assert by_field[POLICY_NUMBER_FIELD].status == "persisted"
    assert by_field[EFFECTIVE_DATE_FIELD].status == "persisted"
    assert by_field[EXPIRATION_DATE_FIELD].status == "persisted"
    assert by_field[INSURED_NAME_FIELD].status == "persisted"
    assert by_field[CARRIER_NAME_FIELD].status == "persisted"
    assert by_field[UNDERWRITER_NAME_FIELD].status == "persisted"
    assert by_field[NAIC_NUMBER_FIELD].status == "failed"
    assert by_field[NAIC_NUMBER_FIELD].reason_code == "extractor_failed"

    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=POLICY_NUMBER_FIELD)
            .count()
            >= 1
        )
        assert (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=EFFECTIVE_DATE_FIELD)
            .count()
            >= 1
        )
        assert (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=NAIC_NUMBER_FIELD)
            .count()
            == 0
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=POLICY_NUMBER_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=EFFECTIVE_DATE_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=EXPIRATION_DATE_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=INSURED_NAME_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=CARRIER_NAME_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=UNDERWRITER_NAME_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=NAIC_NUMBER_EXTRACTOR_NAME,
            )
            .count()
            == 0
        )


def test_telemetry_identity_from_naic_number_outcome():
    outcome = CandidatePersistenceOutcome(
        status="persisted",
        reason_code=None,
        candidate_count=2,
        valid_candidate_count=1,
        evidence_link_count=1,
        unresolved_evidence_count=0,
        duration_ms=4,
        field_name=NAIC_NUMBER_FIELD,
        extractor_name=NAIC_NUMBER_EXTRACTOR_NAME,
        extractor_version=NAIC_NUMBER_EXTRACTOR_VERSION,
        configuration_fingerprint=NAIC_NUMBER_CONFIGURATION_FINGERPRINT,
    )
    captured: dict = {}

    def fake_log_event(event_name, **kwargs):
        captured["event"] = event_name
        captured.update(kwargs)
        return {"event": event_name}

    import core.application.extraction_jobs as extraction_jobs

    previous = extraction_jobs.log_event
    extraction_jobs.log_event = fake_log_event
    try:
        ExtractionJobService._emit_candidate_persistence_telemetry(outcome)
    finally:
        extraction_jobs.log_event = previous

    metadata = captured["metadata"]
    assert metadata["field_name"] == NAIC_NUMBER_FIELD
    assert metadata["extractor_name"] == NAIC_NUMBER_EXTRACTOR_NAME
    assert metadata["extractor_version"] == NAIC_NUMBER_EXTRACTOR_VERSION
    assert (
        metadata["configuration_fingerprint"] == NAIC_NUMBER_CONFIGURATION_FINGERPRINT
    )
    forbidden = {
        "text",
        "filename",
        "naic_number",
        "raw_value",
        "normalized_value",
        "snippet",
        "content",
    }
    assert forbidden.isdisjoint(metadata.keys())


def test_persist_form_number_candidates_success(tmp_path):
    engine = init_db(str(tmp_path / "form-success.db"))
    representation = _representation_with_words("Form#", "CA2001")

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-FORM-OK")
        core = persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        assert core.status == "persisted"
        outcome = persist_form_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.field_name == FORM_NUMBER_FIELD
    assert outcome.extractor_name == FORM_NUMBER_EXTRACTOR_NAME
    assert outcome.candidate_count >= 1
    assert outcome.valid_candidate_count >= 1
    assert outcome.evidence_link_count >= 1

    with UnitOfWork(engine) as uow:
        extractor_runs = (
            uow.session.query(PipelineComponentRun)
            .filter_by(component_type=COMPONENT_TYPE_FIELD_EXTRACTOR)
            .all()
        )
        assert len(extractor_runs) == 1
        assert extractor_runs[0].implementation_name == FORM_NUMBER_EXTRACTOR_NAME
        assert extractor_runs[0].implementation_version == FORM_NUMBER_EXTRACTOR_VERSION
        assert (
            extractor_runs[0].config_fingerprint == FORM_NUMBER_CONFIGURATION_FINGERPRINT
        )

        candidates = uow.session.query(ExtractionCandidate).all()
        assert len(candidates) == outcome.candidate_count
        assert all(c.field_name == FORM_NUMBER_FIELD for c in candidates)
        assert all(c.tenant_id == 1 for c in candidates)
        assert any(c.validation_status == "valid" for c in candidates)
        assert any(c.normalized_value == "CA2001" for c in candidates)
        # M07R-C: form_number identity unwired (M07R-C2); columns stay NULL.
        assert all(c.entity_type is None for c in candidates)
        assert all(c.entity_key is None for c in candidates)
        assert all(c.ordinal is None for c in candidates)

        evidence = uow.session.query(ExtractionCandidateEvidence).all()
        assert len(evidence) == outcome.evidence_link_count
        regions = {r.id: r for r in uow.session.query(DocumentRegion).all()}
        pages = {p.id: p for p in uow.session.query(DocumentPage).all()}
        for row in evidence:
            region = regions[row.region_id]
            page = pages[region.page_id]
            assert region.region_type == "word"
            assert row.page_number == page.page_number

    # Multi-token identifier span (separate representation; same writer path).
    multi = _representation_with_words("Form", "Number", "CA", "20", "01")
    with UnitOfWork(engine) as uow:
        document = uow.session.query(Document).one()
        run = uow.session.query(ExtractionRun).one()
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=multi,
        )
        multi_outcome = persist_form_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=multi,
        )
        uow.commit()
    assert multi_outcome.status == "persisted"
    with UnitOfWork(engine) as uow:
        multi_rows = (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=FORM_NUMBER_FIELD)
            .all()
        )
        assert any(c.normalized_value == "CA 20 01" for c in multi_rows)


def test_persist_form_number_empty_still_writes_component_run(tmp_path):
    engine = init_db(str(tmp_path / "form-empty.db"))
    representation = _representation_with_words("Policy", "Number", "ABC-12345")

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-FORM-EMPTY")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        outcome = persist_form_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.candidate_count == 0
    assert outcome.field_name == FORM_NUMBER_FIELD
    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=FORM_NUMBER_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=FORM_NUMBER_FIELD)
            .count()
            == 0
        )


def test_persist_form_number_invalid_characters(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "form-invalid.db"))
    representation = _representation_with_words("Form#", "CA2001")

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-FORM-INV")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )

        def fake_extract(_representation):
            return (
                FieldCandidate(
                    field_name=FORM_NUMBER_FIELD,
                    value="CA@2001",
                    producer_id="test",
                    evidence_refs=("page=1;word=0",),
                ),
                FieldCandidate(
                    field_name=FORM_NUMBER_FIELD,
                    value="CA2001",
                    producer_id="test",
                    evidence_refs=("page=1;word=1",),
                ),
            )

        monkeypatch.setattr(
            "core.application.candidate_persistence.extract_form_number_candidates",
            fake_extract,
        )
        outcome = persist_form_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.candidate_count >= 2
    with UnitOfWork(engine) as uow:
        rows = (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=FORM_NUMBER_FIELD)
            .all()
        )
        statuses = {row.validation_status for row in rows}
        assert "valid" in statuses
        assert "invalid" in statuses
        invalid = [row for row in rows if row.validation_status == "invalid"]
        assert any(row.validation_reason_code == "invalid_characters" for row in invalid)
        assert any(row.normalized_value == "CA2001" for row in rows)


def test_append_coexists_all_eight_fields(tmp_path):
    engine = init_db(str(tmp_path / "eight-idempotent.db"))
    # Compact labels keep the shared _word_page fixture within 0..1 bounds (max 18 tokens).
    first = _representation_with_words(
        "Policy#",
        "FIRST-12345",
        "EffDate",
        "01/15/2024",
        "ExpDate",
        "01/15/2025",
        "NamedInsured",
        "Alice",
        "Carrier",
        "Progressive",
        "Underwriter",
        "UFCC",
        "NAIC",
        "24260",
        "Form#",
        "CA2001",
    )
    second = _representation_with_words(
        "Policy#",
        "SECOND-99999",
        "EffDate",
        "06/01/2025",
        "ExpDate",
        "06/01/2026",
        "NamedInsured",
        "Bob",
        "Carrier",
        "Geico",
        "Underwriter",
        "MMIC",
        "NAIC",
        "01234",
        "Form#",
        "CA9999",
    )

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-EIGHT-IDEM")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_policy_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_effective_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_expiration_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_insured_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_carrier_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_underwriter_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_naic_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_form_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )

        second_core = persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        assert second_core.status == "persisted"
        persist_policy_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        persist_effective_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        persist_expiration_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        persist_insured_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        persist_carrier_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        persist_underwriter_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        persist_naic_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        persist_form_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        uow.commit()

    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(component_type=COMPONENT_TYPE_FIELD_EXTRACTOR)
            .count()
            == 16
        )
        pn_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=POLICY_NUMBER_FIELD)
            .all()
        ]
        ed_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=EFFECTIVE_DATE_FIELD)
            .all()
        ]
        exp_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=EXPIRATION_DATE_FIELD)
            .all()
        ]
        ins_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=INSURED_NAME_FIELD)
            .all()
        ]
        car_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=CARRIER_NAME_FIELD)
            .all()
        ]
        uw_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=UNDERWRITER_NAME_FIELD)
            .all()
        ]
        naic_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=NAIC_NUMBER_FIELD)
            .all()
        ]
        form_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=FORM_NUMBER_FIELD)
            .all()
        ]
        assert any("SECOND" in v for v in pn_values)
        assert any("FIRST" in v for v in pn_values)
        assert "2025-06-01" in ed_values
        assert "2024-01-15" in ed_values
        assert "2026-06-01" in exp_values
        assert "2025-01-15" in exp_values
        assert "bob" in ins_values
        assert "alice" in ins_values
        assert "geico" in car_values
        assert "progressive" in car_values
        assert "mmic" in uw_values
        assert "ufcc" in uw_values
        assert "01234" in naic_values
        assert "24260" in naic_values
        assert "CA9999" in form_values
        assert "CA2001" in form_values


def test_form_number_unresolved_evidence_ref_skipped(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "form-unresolved.db"))
    representation = _representation_with_words("Form#", "CA2001")

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-FORM-UNRES")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )

        def fake_extract(_representation):
            return (
                FieldCandidate(
                    field_name=FORM_NUMBER_FIELD,
                    value="CA2001",
                    producer_id="test",
                    evidence_refs=("page=1;word=0", "page=99;word=0", "not-a-ref"),
                ),
            )

        monkeypatch.setattr(
            "core.application.candidate_persistence.extract_form_number_candidates",
            fake_extract,
        )
        outcome = persist_form_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.candidate_count == 1
    assert outcome.unresolved_evidence_count == 2
    assert outcome.evidence_link_count == 1


def test_form_number_tenant_mismatch_refuses_rows(tmp_path):
    engine = init_db(str(tmp_path / "form-tenant.db"))
    representation = _representation_with_words("Form#", "CA2001")

    with UnitOfWork(engine) as uow:
        policy = _policy(policy_number="POL-FORM-TENANT")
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
            tenant_id=2,
            correlation_id="form-tenant",
            document_sha256=document.sha256,
            status="succeeded",
            document_id=document.id,
            policy_id=policy.id,
            started_at=datetime.utcnow(),
        )
        uow.session.add(run)
        uow.session.flush()
        outcome = persist_form_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "failed"
    assert outcome.reason_code == "tenant_mismatch"
    assert outcome.field_name == FORM_NUMBER_FIELD
    with UnitOfWork(engine) as uow:
        assert uow.session.query(ExtractionCandidate).count() == 0


def test_field_independence_form_number_failure(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "indep-form-fail.db"))
    store = InMemoryArtifactStore()
    pdf = _pdf_with_policy_and_effective_date()
    job_uuid, _sha, _ = _seed_user_and_job(
        engine, store, idempotency_key="indep-form-1", pdf=pdf
    )
    _execute_with_payload(
        engine,
        store,
        job_uuid,
        _saveable_payload(policy_number="POL-INDEP-FORM"),
        pdf=pdf,
    )

    outcomes: list[CandidatePersistenceOutcome] = []
    with UnitOfWork(engine) as uow:
        service = ExtractionJobService(
            uow.session,
            store,
            actor=_actor(),
            document_core_persistence_mode="shadow",
            candidate_persistence_mode="shadow",
        )
        monkeypatch.setattr(
            "core.application.candidate_persistence.extract_form_number_candidates",
            lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("form boom")),
        )

        def capture(outcome):
            outcomes.append(outcome)

        service._emit_candidate_persistence_telemetry = capture  # type: ignore[method-assign]
        result = service.save_review_for_job(job_uuid, idempotency_key="indep-form-save-1")
        uow.commit()

    assert result.success is True
    assert result.disposition == "saved"
    by_field = {o.field_name: o for o in outcomes}
    assert by_field[POLICY_NUMBER_FIELD].status == "persisted"
    assert by_field[EFFECTIVE_DATE_FIELD].status == "persisted"
    assert by_field[EXPIRATION_DATE_FIELD].status == "persisted"
    assert by_field[INSURED_NAME_FIELD].status == "persisted"
    assert by_field[CARRIER_NAME_FIELD].status == "persisted"
    assert by_field[UNDERWRITER_NAME_FIELD].status == "persisted"
    assert by_field[NAIC_NUMBER_FIELD].status == "persisted"
    assert by_field[FORM_NUMBER_FIELD].status == "failed"
    assert by_field[FORM_NUMBER_FIELD].reason_code == "extractor_failed"

    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=POLICY_NUMBER_FIELD)
            .count()
            >= 1
        )
        assert (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=EFFECTIVE_DATE_FIELD)
            .count()
            >= 1
        )
        assert (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=FORM_NUMBER_FIELD)
            .count()
            == 0
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=POLICY_NUMBER_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=EFFECTIVE_DATE_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=EXPIRATION_DATE_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=INSURED_NAME_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=CARRIER_NAME_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=UNDERWRITER_NAME_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=NAIC_NUMBER_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=FORM_NUMBER_EXTRACTOR_NAME,
            )
            .count()
            == 0
        )


def test_telemetry_identity_from_form_number_outcome():
    outcome = CandidatePersistenceOutcome(
        status="persisted",
        reason_code=None,
        candidate_count=2,
        valid_candidate_count=1,
        evidence_link_count=1,
        unresolved_evidence_count=0,
        duration_ms=4,
        field_name=FORM_NUMBER_FIELD,
        extractor_name=FORM_NUMBER_EXTRACTOR_NAME,
        extractor_version=FORM_NUMBER_EXTRACTOR_VERSION,
        configuration_fingerprint=FORM_NUMBER_CONFIGURATION_FINGERPRINT,
    )
    captured: dict = {}

    def fake_log_event(event_name, **kwargs):
        captured["event"] = event_name
        captured.update(kwargs)
        return {"event": event_name}

    import core.application.extraction_jobs as extraction_jobs

    previous = extraction_jobs.log_event
    extraction_jobs.log_event = fake_log_event
    try:
        ExtractionJobService._emit_candidate_persistence_telemetry(outcome)
    finally:
        extraction_jobs.log_event = previous

    metadata = captured["metadata"]
    assert metadata["field_name"] == FORM_NUMBER_FIELD
    assert metadata["extractor_name"] == FORM_NUMBER_EXTRACTOR_NAME
    assert metadata["extractor_version"] == FORM_NUMBER_EXTRACTOR_VERSION
    assert (
        metadata["configuration_fingerprint"] == FORM_NUMBER_CONFIGURATION_FINGERPRINT
    )
    forbidden = {
        "text",
        "filename",
        "endorsement_form_number",
        "form_number",
        "raw_value",
        "normalized_value",
        "snippet",
        "content",
    }
    assert forbidden.isdisjoint(metadata.keys())


def test_persist_vin_candidates_success(tmp_path):
    engine = init_db(str(tmp_path / "vin-success.db"))
    representation = _representation_with_words(
        "VIN",
        "1HGCM82633A004352",
        "VIN",
        "1FTBW2CM5HKA12345",
    )

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-VIN-OK")
        core = persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        assert core.status == "persisted"
        outcome = persist_vin_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.field_name == VIN_FIELD
    assert outcome.field_name == "vehicles[].vin"
    assert outcome.extractor_name == VIN_EXTRACTOR_NAME
    assert outcome.candidate_count >= 2
    assert outcome.valid_candidate_count >= 2
    assert outcome.evidence_link_count >= 1

    with UnitOfWork(engine) as uow:
        extractor_runs = (
            uow.session.query(PipelineComponentRun)
            .filter_by(component_type=COMPONENT_TYPE_FIELD_EXTRACTOR)
            .all()
        )
        assert len(extractor_runs) == 1
        assert extractor_runs[0].implementation_name == VIN_EXTRACTOR_NAME
        assert extractor_runs[0].implementation_version == VIN_EXTRACTOR_VERSION
        assert extractor_runs[0].config_fingerprint == VIN_CONFIGURATION_FINGERPRINT

        candidates = (
            uow.session.query(ExtractionCandidate)
            .order_by(ExtractionCandidate.ordinal)
            .all()
        )
        assert len(candidates) == outcome.candidate_count
        assert all(c.field_name == VIN_FIELD for c in candidates)
        assert all(c.field_name == "vehicles[].vin" for c in candidates)
        assert all(c.tenant_id == 1 for c in candidates)
        assert any(c.validation_status == "valid" for c in candidates)
        assert any(c.normalized_value == "1HGCM82633A004352" for c in candidates)
        assert all(c.entity_type == "vehicle" for c in candidates)
        ordinals = [c.ordinal for c in candidates]
        assert ordinals == list(range(1, len(candidates) + 1))
        assert len(set(ordinals)) == len(ordinals)
        by_key = {c.entity_key: c for c in candidates if c.entity_key}
        assert "1HGCM82633A004352" in by_key
        assert "1FTBW2CM5HKA12345" in by_key
        for row in candidates:
            if row.validation_status == "valid":
                assert row.entity_key == row.normalized_value

        evidence = uow.session.query(ExtractionCandidateEvidence).all()
        assert len(evidence) == outcome.evidence_link_count
        regions = {r.id: r for r in uow.session.query(DocumentRegion).all()}
        pages = {p.id: p for p in uow.session.query(DocumentPage).all()}
        for row in evidence:
            region = regions[row.region_id]
            page = pages[region.page_id]
            assert region.region_type == "word"
            assert row.page_number == page.page_number


def test_persist_vin_empty_still_writes_component_run(tmp_path):
    engine = init_db(str(tmp_path / "vin-empty.db"))
    representation = _representation_with_words("Policy", "Number", "ABC-12345")

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-VIN-EMPTY")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        outcome = persist_vin_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.candidate_count == 0
    assert outcome.field_name == VIN_FIELD
    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=VIN_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=VIN_FIELD)
            .count()
            == 0
        )


def test_persist_vin_invalid_wrong_length_and_characters(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "vin-invalid.db"))
    representation = _representation_with_words("VIN", "1HGCM82633A004352")

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-VIN-INV")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )

        def fake_extract(_representation):
            return (
                FieldCandidate(
                    field_name=VIN_FIELD,
                    value="1HGCM82633A00435",  # 16 chars, valid charset
                    producer_id="test",
                    evidence_refs=("page=1;word=0",),
                    entity_type="vehicle",
                    entity_key=None,
                    ordinal=1,
                ),
                FieldCandidate(
                    field_name=VIN_FIELD,
                    value="1HGCM82633A00435I",  # contains I
                    producer_id="test",
                    evidence_refs=("page=1;word=1",),
                    entity_type="vehicle",
                    entity_key=None,
                    ordinal=2,
                ),
                FieldCandidate(
                    field_name=VIN_FIELD,
                    value="1HGCM82633A004352",
                    producer_id="test",
                    evidence_refs=("page=1;word=1",),
                    entity_type="vehicle",
                    entity_key="1HGCM82633A004352",
                    ordinal=3,
                ),
            )

        monkeypatch.setattr(
            "core.application.candidate_persistence.extract_vin_candidates",
            fake_extract,
        )
        outcome = persist_vin_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.candidate_count >= 3
    with UnitOfWork(engine) as uow:
        rows = (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=VIN_FIELD)
            .order_by(ExtractionCandidate.ordinal)
            .all()
        )
        statuses = {row.validation_status for row in rows}
        assert "valid" in statuses
        assert "invalid" in statuses
        invalid = [row for row in rows if row.validation_status == "invalid"]
        assert any(row.validation_reason_code == "wrong_length" for row in invalid)
        assert any(row.validation_reason_code == "invalid_characters" for row in invalid)
        assert any(row.normalized_value == "1HGCM82633A004352" for row in rows)
        assert all(row.entity_type == "vehicle" for row in rows)
        assert [row.ordinal for row in rows] == [1, 2, 3]
        for row in invalid:
            assert row.entity_key is None
            assert row.ordinal is not None
        valid = [row for row in rows if row.validation_status == "valid"]
        assert all(row.entity_key == "1HGCM82633A004352" for row in valid)


def test_append_coexists_all_nine_fields(tmp_path):
    engine = init_db(str(tmp_path / "nine-idempotent.db"))
    # Compact labels keep the shared _word_page fixture within 0..1 bounds (max 18 tokens).
    first = _representation_with_words(
        "Policy#",
        "FIRST-12345",
        "EffDate",
        "01/15/2024",
        "ExpDate",
        "01/15/2025",
        "NamedInsured",
        "Alice",
        "Carrier",
        "Progressive",
        "Underwriter",
        "UFCC",
        "NAIC",
        "24260",
        "Form#",
        "CA2001",
        "VIN",
        "1HGCM82633A004352",
    )
    second = _representation_with_words(
        "Policy#",
        "SECOND-99999",
        "EffDate",
        "06/01/2025",
        "ExpDate",
        "06/01/2026",
        "NamedInsured",
        "Bob",
        "Carrier",
        "Geico",
        "Underwriter",
        "MMIC",
        "NAIC",
        "01234",
        "Form#",
        "CA9999",
        "VIN",
        "5YJSA1E14HF000001",
    )

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-NINE-IDEM")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_policy_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_effective_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_expiration_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_insured_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_carrier_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_underwriter_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_naic_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_form_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )
        persist_vin_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=first,
        )

        second_core = persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        assert second_core.status == "persisted"
        persist_policy_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        persist_effective_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        persist_expiration_date_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        persist_insured_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        persist_carrier_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        persist_underwriter_name_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        persist_naic_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        persist_form_number_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        persist_vin_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=second,
        )
        uow.commit()

    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(component_type=COMPONENT_TYPE_FIELD_EXTRACTOR)
            .count()
            == 18
        )
        pn_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=POLICY_NUMBER_FIELD)
            .all()
        ]
        ed_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=EFFECTIVE_DATE_FIELD)
            .all()
        ]
        exp_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=EXPIRATION_DATE_FIELD)
            .all()
        ]
        ins_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=INSURED_NAME_FIELD)
            .all()
        ]
        car_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=CARRIER_NAME_FIELD)
            .all()
        ]
        uw_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=UNDERWRITER_NAME_FIELD)
            .all()
        ]
        naic_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=NAIC_NUMBER_FIELD)
            .all()
        ]
        form_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=FORM_NUMBER_FIELD)
            .all()
        ]
        vin_values = [
            str(c.normalized_value)
            for c in uow.session.query(ExtractionCandidate)
            .filter_by(field_name=VIN_FIELD)
            .all()
        ]
        assert any("SECOND" in v for v in pn_values)
        assert any("FIRST" in v for v in pn_values)
        assert "2025-06-01" in ed_values
        assert "2024-01-15" in ed_values
        assert "2026-06-01" in exp_values
        assert "2025-01-15" in exp_values
        assert "bob" in ins_values
        assert "alice" in ins_values
        assert "geico" in car_values
        assert "progressive" in car_values
        assert "mmic" in uw_values
        assert "ufcc" in uw_values
        assert "01234" in naic_values
        assert "24260" in naic_values
        assert "CA9999" in form_values
        assert "CA2001" in form_values
        assert "5YJSA1E14HF000001" in vin_values
        assert "1HGCM82633A004352" in vin_values


def test_vin_unresolved_evidence_ref_skipped(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "vin-unresolved.db"))
    representation = _representation_with_words("VIN", "1HGCM82633A004352")

    with UnitOfWork(engine) as uow:
        document, run = _seed_document_and_run(uow.session, policy_number="POL-VIN-UNRES")
        persist_document_core(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )

        def fake_extract(_representation):
            return (
                FieldCandidate(
                    field_name=VIN_FIELD,
                    value="1HGCM82633A004352",
                    producer_id="test",
                    evidence_refs=("page=1;word=0", "page=99;word=0", "not-a-ref"),
                ),
            )

        monkeypatch.setattr(
            "core.application.candidate_persistence.extract_vin_candidates",
            fake_extract,
        )
        outcome = persist_vin_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "persisted"
    assert outcome.candidate_count == 1
    assert outcome.unresolved_evidence_count == 2
    assert outcome.evidence_link_count == 1


def test_vin_tenant_mismatch_refuses_rows(tmp_path):
    engine = init_db(str(tmp_path / "vin-tenant.db"))
    representation = _representation_with_words("VIN", "1HGCM82633A004352")

    with UnitOfWork(engine) as uow:
        policy = _policy(policy_number="POL-VIN-TENANT")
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
            tenant_id=2,
            correlation_id="vin-tenant",
            document_sha256=document.sha256,
            status="succeeded",
            document_id=document.id,
            policy_id=policy.id,
            started_at=datetime.utcnow(),
        )
        uow.session.add(run)
        uow.session.flush()
        outcome = persist_vin_candidates(
            uow.session,
            document=document,
            extraction_run_id=int(run.id),
            representation=representation,
        )
        uow.commit()

    assert outcome.status == "failed"
    assert outcome.reason_code == "tenant_mismatch"
    assert outcome.field_name == VIN_FIELD
    with UnitOfWork(engine) as uow:
        assert uow.session.query(ExtractionCandidate).count() == 0


def test_field_independence_vin_failure(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "indep-vin-fail.db"))
    store = InMemoryArtifactStore()
    pdf = _pdf_with_policy_and_effective_date()
    job_uuid, _sha, _ = _seed_user_and_job(
        engine, store, idempotency_key="indep-vin-1", pdf=pdf
    )
    _execute_with_payload(
        engine,
        store,
        job_uuid,
        _saveable_payload(policy_number="POL-INDEP-VIN"),
        pdf=pdf,
    )

    outcomes: list[CandidatePersistenceOutcome] = []
    with UnitOfWork(engine) as uow:
        service = ExtractionJobService(
            uow.session,
            store,
            actor=_actor(),
            document_core_persistence_mode="shadow",
            candidate_persistence_mode="shadow",
        )
        monkeypatch.setattr(
            "core.application.candidate_persistence.extract_vin_candidates",
            lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("vin boom")),
        )

        def capture(outcome):
            outcomes.append(outcome)

        service._emit_candidate_persistence_telemetry = capture  # type: ignore[method-assign]
        result = service.save_review_for_job(job_uuid, idempotency_key="indep-vin-save-1")
        uow.commit()

    assert result.success is True
    assert result.disposition == "saved"
    by_field = {o.field_name: o for o in outcomes}
    assert by_field[POLICY_NUMBER_FIELD].status == "persisted"
    assert by_field[EFFECTIVE_DATE_FIELD].status == "persisted"
    assert by_field[EXPIRATION_DATE_FIELD].status == "persisted"
    assert by_field[INSURED_NAME_FIELD].status == "persisted"
    assert by_field[CARRIER_NAME_FIELD].status == "persisted"
    assert by_field[UNDERWRITER_NAME_FIELD].status == "persisted"
    assert by_field[NAIC_NUMBER_FIELD].status == "persisted"
    assert by_field[FORM_NUMBER_FIELD].status == "persisted"
    assert by_field[VIN_FIELD].status == "failed"
    assert by_field[VIN_FIELD].reason_code == "extractor_failed"

    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=POLICY_NUMBER_FIELD)
            .count()
            >= 1
        )
        assert (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=EFFECTIVE_DATE_FIELD)
            .count()
            >= 1
        )
        assert (
            uow.session.query(ExtractionCandidate)
            .filter_by(field_name=VIN_FIELD)
            .count()
            == 0
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=POLICY_NUMBER_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=EFFECTIVE_DATE_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=EXPIRATION_DATE_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=INSURED_NAME_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=CARRIER_NAME_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=UNDERWRITER_NAME_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=NAIC_NUMBER_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=FORM_NUMBER_EXTRACTOR_NAME,
            )
            .count()
            == 1
        )
        assert (
            uow.session.query(PipelineComponentRun)
            .filter_by(
                component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
                implementation_name=VIN_EXTRACTOR_NAME,
            )
            .count()
            == 0
        )


def test_telemetry_identity_from_vin_outcome():
    outcome = CandidatePersistenceOutcome(
        status="persisted",
        reason_code=None,
        candidate_count=2,
        valid_candidate_count=1,
        evidence_link_count=1,
        unresolved_evidence_count=0,
        duration_ms=4,
        field_name=VIN_FIELD,
        extractor_name=VIN_EXTRACTOR_NAME,
        extractor_version=VIN_EXTRACTOR_VERSION,
        configuration_fingerprint=VIN_CONFIGURATION_FINGERPRINT,
    )
    captured: dict = {}

    def fake_log_event(event_name, **kwargs):
        captured["event"] = event_name
        captured.update(kwargs)
        return {"event": event_name}

    import core.application.extraction_jobs as extraction_jobs

    previous = extraction_jobs.log_event
    extraction_jobs.log_event = fake_log_event
    try:
        ExtractionJobService._emit_candidate_persistence_telemetry(outcome)
    finally:
        extraction_jobs.log_event = previous

    metadata = captured["metadata"]
    assert metadata["field_name"] == VIN_FIELD
    assert metadata["extractor_name"] == VIN_EXTRACTOR_NAME
    assert metadata["extractor_version"] == VIN_EXTRACTOR_VERSION
    assert metadata["configuration_fingerprint"] == VIN_CONFIGURATION_FINGERPRINT
    forbidden = {
        "text",
        "filename",
        "vin",
        "raw_value",
        "normalized_value",
        "snippet",
        "content",
    }
    assert forbidden.isdisjoint(metadata.keys())
