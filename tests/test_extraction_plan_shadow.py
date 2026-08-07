from __future__ import annotations

import hashlib
from types import SimpleNamespace

import pytest

from core.application import extraction_plan_shadow as plan_shadow
from core.application.shared_document_representation import make_shared_process
from core.document_intelligence_contracts import (
    DocumentPage,
    DocumentRepresentation,
    ExtractionPlan,
    ProcessorIdentity,
    SourceDocument,
    SourceDocumentInput,
)
from core.extraction_service import ExtractionService
from core.platform.config import RuntimeSettings, resolve_extraction_plan_mode
from core.platform.runtime import AppRuntime
from core.platform.streamlit_adapter import runtime_settings_from_streamlit


def _representation(source: SourceDocument) -> DocumentRepresentation:
    return DocumentRepresentation(
        source=source,
        pages=(DocumentPage(number=1),),
        processor=ProcessorIdentity("local-test", "1.0", "a" * 64),
    )


def test_resolve_extraction_plan_mode_default_shadow_and_rejects_other():
    assert resolve_extraction_plan_mode({}) == "disabled"
    assert RuntimeSettings.from_env({}).extraction_plan_mode == "disabled"
    assert (
        RuntimeSettings.from_env({"EXTRACTION_PLAN_MODE": " SHADOW "}).extraction_plan_mode
        == "shadow"
    )
    with pytest.raises(ValueError, match="EXTRACTION_PLAN_MODE"):
        resolve_extraction_plan_mode({"EXTRACTION_PLAN_MODE": "enabled"})


def test_build_shadow_extraction_plan_ids_by_candidate_generation_mode():
    shadowed = plan_shadow.build_shadow_extraction_plan(
        candidate_generation_mode="shadow"
    )
    assert isinstance(shadowed, ExtractionPlan)
    assert shadowed.document_type is None
    assert shadowed.policy_type is None
    assert shadowed.extractor_ids == plan_shadow.REGISTERED_DETERMINISTIC_EXTRACTOR_IDS
    assert len(shadowed.extractor_ids) == 9

    disabled = plan_shadow.build_shadow_extraction_plan(
        candidate_generation_mode="disabled"
    )
    assert isinstance(disabled, ExtractionPlan)
    assert disabled.extractor_ids == ()


def test_observe_plan_shadow_emits_allowlisted_event_without_values():
    emitted: list[tuple[str, dict]] = []
    outcome = plan_shadow.observe_extraction_plan_shadow(
        candidate_generation_mode="shadow",
        emit=lambda name, **kwargs: emitted.append((name, kwargs)),
    )
    assert outcome.status == "success"
    assert outcome.extractor_id_count == 9
    assert len(emitted) == 1
    event_name, payload = emitted[0]
    assert event_name == "extraction_plan_shadow_observed"
    metadata = payload["metadata"]
    assert set(metadata) == {
        "mode",
        "extractor_id_count",
        "extractor_ids",
        "candidate_generation_mode",
        "provider_call_count",
        "retry_count",
        "estimated_cost_usd",
    }
    assert metadata["mode"] == "shadow"
    assert metadata["extractor_id_count"] == 9
    assert metadata["extractor_ids"] == list(
        plan_shadow.REGISTERED_DETERMINISTIC_EXTRACTOR_IDS
    )
    assert metadata["candidate_generation_mode"] == "shadow"
    assert metadata["provider_call_count"] == 0
    assert metadata["retry_count"] == 0
    assert metadata["estimated_cost_usd"] == 0.0
    assert "1FTBW" not in str(metadata)
    assert "safe-test-pdf" not in str(metadata)


def test_observe_plan_shadow_empty_ids_when_candidate_generation_disabled():
    emitted: list[dict] = []
    outcome = plan_shadow.observe_extraction_plan_shadow(
        candidate_generation_mode="disabled",
        emit=lambda _name, **kwargs: emitted.append(kwargs),
    )
    assert outcome.status == "success"
    assert outcome.extractor_id_count == 0
    assert emitted[0]["metadata"]["extractor_ids"] == []
    assert emitted[0]["metadata"]["extractor_id_count"] == 0


def test_observe_plan_shadow_contains_failures(monkeypatch):
    emitted: list[dict] = []

    def boom(*, candidate_generation_mode: str):
        raise RuntimeError("plan boom")

    monkeypatch.setattr(plan_shadow, "build_shadow_extraction_plan", boom)
    outcome = plan_shadow.observe_extraction_plan_shadow(
        candidate_generation_mode="shadow",
        emit=lambda _name, **kwargs: emitted.append(kwargs),
    )

    assert outcome.status == "failure"
    assert outcome.failure_code == plan_shadow.EXTRACTION_PLAN_SHADOW_FAILED
    assert emitted[0]["metadata"] == {
        "mode": "shadow",
        "failure_code": plan_shadow.EXTRACTION_PLAN_SHADOW_FAILED,
    }


def test_make_shared_process_parses_once_per_sha256():
    content = b"shared-parse-bytes"
    source = SourceDocument(sha256=hashlib.sha256(content).hexdigest())
    calls: list[SourceDocumentInput] = []

    def inner(source_input: SourceDocumentInput) -> DocumentRepresentation:
        calls.append(source_input)
        return _representation(source_input.source)

    process = make_shared_process(inner=inner)
    first = process(SourceDocumentInput(source=source, content=content))
    second = process(SourceDocumentInput(source=source, content=content))
    assert first is second
    assert len(calls) == 1


def test_extraction_service_disabled_plan_mode_emits_no_plan_event(monkeypatch):
    import core.extraction_service as extraction_service

    result = ({"policy": "baseline"}, {"usage": 1}, None)
    plan_calls: list[object] = []
    monkeypatch.setattr(extraction_service, "process_pdf", lambda *_a, **_k: result)
    service = ExtractionService(
        object(),
        extraction_plan_mode="disabled",
        extraction_plan_shadow_runner=lambda **_kwargs: plan_calls.append("ran"),
    )
    assert service.process_pdf(b"document", "key") is result
    assert plan_calls == []


def test_extraction_service_plan_shadow_once_preserves_baseline(monkeypatch):
    import core.extraction_service as extraction_service

    result = ({"policy": "baseline"}, {"usage": 1}, None)
    plan_calls: list[dict] = []
    monkeypatch.setattr(extraction_service, "process_pdf", lambda *_a, **_k: result)
    service = ExtractionService(
        object(),
        extraction_plan_mode="shadow",
        candidate_generation_mode="shadow",
        extraction_plan_shadow_runner=lambda **kwargs: plan_calls.append(kwargs)
        or plan_shadow.ExtractionPlanShadowOutcome(status="success", duration_ms=1),
        policy_number_shadow_runner=lambda *_a, **_k: None,
        effective_date_shadow_runner=lambda *_a, **_k: None,
        expiration_date_shadow_runner=lambda *_a, **_k: None,
        insured_name_shadow_runner=lambda *_a, **_k: None,
        carrier_name_shadow_runner=lambda *_a, **_k: None,
        underwriter_name_shadow_runner=lambda *_a, **_k: None,
        naic_number_shadow_runner=lambda *_a, **_k: None,
        form_number_shadow_runner=lambda *_a, **_k: None,
        vin_shadow_runner=lambda *_a, **_k: None,
    )
    assert service.process_pdf(b"document", "key") is result
    assert len(plan_calls) == 1
    assert plan_calls[0]["candidate_generation_mode"] == "shadow"


def test_extraction_service_plan_runner_failure_still_returns_baseline_and_runs_fields(
    monkeypatch,
):
    import core.extraction_service as extraction_service

    result = ({"baseline": True}, {}, None)
    field_calls = {"policy": 0}
    monkeypatch.setattr(extraction_service, "process_pdf", lambda *_a, **_k: result)
    service = ExtractionService(
        object(),
        extraction_plan_mode="shadow",
        candidate_generation_mode="shadow",
        extraction_plan_shadow_runner=lambda **_kwargs: (_ for _ in ()).throw(
            RuntimeError("plan failed")
        ),
        policy_number_shadow_runner=lambda *_a, **_k: field_calls.__setitem__(
            "policy", field_calls["policy"] + 1
        ),
        effective_date_shadow_runner=lambda *_a, **_k: None,
        expiration_date_shadow_runner=lambda *_a, **_k: None,
        insured_name_shadow_runner=lambda *_a, **_k: None,
        carrier_name_shadow_runner=lambda *_a, **_k: None,
        underwriter_name_shadow_runner=lambda *_a, **_k: None,
        naic_number_shadow_runner=lambda *_a, **_k: None,
        form_number_shadow_runner=lambda *_a, **_k: None,
        vin_shadow_runner=lambda *_a, **_k: None,
    )
    assert service.process_pdf(b"document", "key") is result
    assert field_calls["policy"] == 1


def test_extraction_service_shared_process_parses_once_across_doc_core_and_nine_fields(
    monkeypatch,
):
    import core.extraction_service as extraction_service
    from core.application import document_core_shadow as doc_shadow
    from core.application import policy_number_shadow as policy_shadow
    from core.application import effective_date_shadow as effective_shadow
    from core.application import expiration_date_shadow as expiration_shadow
    from core.application import insured_name_shadow as insured_shadow
    from core.application import carrier_name_shadow as carrier_shadow
    from core.application import underwriter_name_shadow as underwriter_shadow
    from core.application import naic_number_shadow as naic_shadow
    from core.application import form_number_shadow as form_shadow
    from core.application import vin_shadow as vin_module

    result = ({"policy": {}}, {}, None)
    monkeypatch.setattr(extraction_service, "process_pdf", lambda *_a, **_k: result)
    monkeypatch.setattr(doc_shadow, "PdfProcessor", lambda _b: SimpleNamespace(get_page_count=lambda: 1))

    content = b"shared-service-pdf"
    inner_calls: list[SourceDocumentInput] = []

    def inner(source_input: SourceDocumentInput) -> DocumentRepresentation:
        inner_calls.append(source_input)
        return _representation(source_input.source)

    shared = make_shared_process(inner=inner)
    monkeypatch.setattr(
        extraction_service,
        "make_shared_process",
        lambda: shared,
    )

    service = ExtractionService(
        object(),
        document_core_mode="shadow",
        candidate_generation_mode="shadow",
        extraction_plan_mode="shadow",
        shadow_runner=doc_shadow.observe_document_core_shadow,
        policy_number_shadow_runner=policy_shadow.observe_policy_number_shadow,
        effective_date_shadow_runner=effective_shadow.observe_effective_date_shadow,
        expiration_date_shadow_runner=expiration_shadow.observe_expiration_date_shadow,
        insured_name_shadow_runner=insured_shadow.observe_insured_name_shadow,
        carrier_name_shadow_runner=carrier_shadow.observe_carrier_name_shadow,
        underwriter_name_shadow_runner=underwriter_shadow.observe_underwriter_name_shadow,
        naic_number_shadow_runner=naic_shadow.observe_naic_number_shadow,
        form_number_shadow_runner=form_shadow.observe_form_number_shadow,
        vin_shadow_runner=vin_module.observe_vin_shadow,
        extraction_plan_shadow_runner=lambda **_kwargs: plan_shadow.ExtractionPlanShadowOutcome(
            status="success", duration_ms=0, extractor_id_count=9
        ),
    )
    assert service.process_pdf(content, "key") is result
    assert len(inner_calls) == 1
    assert inner_calls[0].source.sha256 == hashlib.sha256(content).hexdigest()


def test_extraction_plan_mode_streamlit_ignores_session_state(monkeypatch):
    monkeypatch.delenv("EXTRACTION_PLAN_MODE", raising=False)
    fake_st = SimpleNamespace(
        session_state={"EXTRACTION_PLAN_MODE": "shadow"},
        secrets={"EXTRACTION_PLAN_MODE": "disabled"},
    )
    assert runtime_settings_from_streamlit(fake_st).extraction_plan_mode == "disabled"
    fake_st.secrets["EXTRACTION_PLAN_MODE"] = "shadow"
    assert runtime_settings_from_streamlit(fake_st).extraction_plan_mode == "shadow"


def test_runtime_propagates_extraction_plan_mode(mock_db_session):
    runtime = AppRuntime(
        engine=mock_db_session.get_bind(),
        settings=RuntimeSettings(extraction_plan_mode="shadow"),
    )
    assert runtime.extraction(mock_db_session).extraction_plan_mode == "shadow"
