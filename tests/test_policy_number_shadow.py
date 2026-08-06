from __future__ import annotations

import hashlib
import inspect
import re
from types import SimpleNamespace

import pytest

from core.application import policy_number_shadow as shadow
from core.document_intelligence_contracts import (
    DocumentPage,
    DocumentRegion,
    DocumentRepresentation,
    FieldCandidate,
    ProcessorIdentity,
    SourceDocument,
    SourceDocumentInput,
)
from core.extraction_service import ExtractionService
from core.platform.config import (
    RuntimeSettings,
    resolve_candidate_generation_mode,
    resolve_shadow_field_comparison_mode,
)
from core.platform.runtime import AppRuntime
from core.platform.streamlit_adapter import runtime_settings_from_streamlit
from modules.extraction.policy_number_candidates import (
    CONFIGURATION_FINGERPRINT,
    POLICY_NUMBER_FIELD,
    extract_policy_number_candidates,
    normalize_policy_number,
    resolve_policy_number,
    validate_policy_number_candidate,
)


_SUCCESS_METADATA_KEYS = {
    "mode",
    "stage",
    "extractor_name",
    "extractor_version",
    "configuration_fingerprint",
    "processor_name",
    "processor_version",
    "candidate_count",
    "valid_candidate_count",
    "distinct_normalized_count",
    "evidence_region_count",
    "resolution_status",
    "resolution_reason_code",
    "field_comparison",
    "provider_call_count",
    "retry_count",
    "token_count",
    "estimated_cost_usd",
}


def _word(page: int, order: int, text: str, left: float = 0.1) -> DocumentRegion:
    return DocumentRegion(
        page_number=page,
        kind="word",
        bounds=(left, 0.1, min(left + 0.2, 1.0), 0.2),
        text=text,
        reading_order=order,
    )


def _representation_from_words(
    pages_words: list[list[str]],
    *,
    configuration_fingerprint: str = "a" * 64,
) -> DocumentRepresentation:
    pages: list[DocumentPage] = []
    for page_index, words in enumerate(pages_words, start=1):
        regions = tuple(
            _word(page_index, order, text, left=0.05 + order * 0.08)
            for order, text in enumerate(words)
        )
        pages.append(
            DocumentPage(
                number=page_index,
                width=100,
                height=200,
                regions=regions,
                native_text=" ".join(words),
            )
        )
    return DocumentRepresentation(
        source=SourceDocument(sha256="b" * 64),
        pages=tuple(pages),
        processor=ProcessorIdentity("local-test", "1.0", configuration_fingerprint),
    )


def _assert_evidence_resolves(
    representation: DocumentRepresentation,
    candidate: FieldCandidate,
) -> None:
    by_page = {
        page.number: {
            region.reading_order for region in page.regions if region.kind == "word"
        }
        for page in representation.pages
    }
    assert candidate.evidence_refs
    for ref in candidate.evidence_refs:
        match = re.fullmatch(r"page=(\d+);word=(\d+)", ref)
        assert match is not None
        page_number = int(match.group(1))
        reading_order = int(match.group(2))
        assert reading_order in by_page[page_number]


def test_normalize_policy_number_is_conservative():
    assert normalize_policy_number("  ab  12-c  ") == "AB 12-C"
    assert normalize_policy_number("abc") == "ABC"


def test_extract_validate_resolve_success_path():
    representation = _representation_from_words(
        [["Policy", "Number", "ABC-12345", "Named", "Insured"]]
    )
    candidates = extract_policy_number_candidates(representation)
    assert len(candidates) >= 1
    assert candidates[0].field_name == POLICY_NUMBER_FIELD
    assert candidates[0].value == "ABC-12345"
    _assert_evidence_resolves(representation, candidates[0])

    validations = tuple(validate_policy_number_candidate(item) for item in candidates)
    assert validations[0].valid is True
    assert validations[0].reason_code == "plausible_format"

    resolution = resolve_policy_number(validations)
    assert resolution.reason_code == "single_normalized_value"
    assert resolution.selected is not None
    assert resolution.selected.value == "ABC-12345"


def test_extract_empty_when_no_label():
    representation = _representation_from_words([["Named", "Insured", "Acme", "Corp"]])
    candidates = extract_policy_number_candidates(representation)
    assert candidates == ()
    resolution = resolve_policy_number(())
    assert resolution.reason_code == "no_valid_candidates"
    assert resolution.selected is None


def test_conflicting_candidates_are_preserved():
    representation = _representation_from_words(
        [
            ["Policy", "Number", "AAA-11111"],
            ["Policy", "No", "BBB-22222"],
        ]
    )
    candidates = extract_policy_number_candidates(representation)
    assert len(candidates) == 2
    validations = tuple(validate_policy_number_candidate(item) for item in candidates)
    resolution = resolve_policy_number(validations)
    assert resolution.reason_code == "conflicting_candidates"
    assert resolution.selected is None
    assert sum(1 for item in validations if item.valid) == 2


def test_duplicate_normalized_values_dedupe_to_single_resolution():
    representation = _representation_from_words(
        [
            ["Policy", "Number", "abc-12345"],
            ["Policy", "Num", "ABC-12345"],
        ]
    )
    candidates = extract_policy_number_candidates(representation)
    assert len(candidates) == 2
    validations = tuple(validate_policy_number_candidate(item) for item in candidates)
    resolution = resolve_policy_number(validations)
    assert resolution.reason_code == "single_normalized_value"
    assert resolution.selected is not None


def test_validation_reason_codes():
    short = FieldCandidate(POLICY_NUMBER_FIELD, "AB", "test", ("page=1;word=0",))
    long = FieldCandidate(POLICY_NUMBER_FIELD, "A" * 31, "test", ("page=1;word=0",))
    bad = FieldCandidate(POLICY_NUMBER_FIELD, "ABC!!12", "test", ("page=1;word=0",))
    assert validate_policy_number_candidate(short).reason_code == "too_short"
    assert validate_policy_number_candidate(long).reason_code == "too_long"
    assert validate_policy_number_candidate(bad).reason_code == "invalid_characters"


def test_shadow_success_allowlists_telemetry_and_match_exact():
    representation = _representation_from_words(
        [["Policy", "Number", "ABC-12345"]],
        configuration_fingerprint=CONFIGURATION_FINGERPRINT,
    )
    emitted: list[tuple[str, dict]] = []

    outcome = shadow.observe_policy_number_shadow(
        b"safe-test-pdf",
        {"policy": {"policy_number": "ABC-12345"}},
        compare=True,
        process=lambda source: (
            representation
            if source.content == b"safe-test-pdf"
            else (_ for _ in ()).throw(AssertionError("unexpected bytes"))
        ),        emit=lambda name, **kwargs: emitted.append((name, kwargs)),
    )

    assert outcome.status == "success"
    assert outcome.candidate_count == 1
    assert outcome.valid_candidate_count == 1
    assert outcome.distinct_normalized_count == 1
    assert outcome.resolution_status == "resolved"
    assert outcome.resolution_reason_code == "single_normalized_value"
    assert outcome.field_comparison == "match_exact"
    assert outcome.configuration_fingerprint == CONFIGURATION_FINGERPRINT
    assert len(emitted) == 1
    assert emitted[0][0] == "policy_number_shadow_observed"
    metadata = emitted[0][1]["metadata"]
    assert set(metadata) == _SUCCESS_METADATA_KEYS
    serialized = str(metadata)
    assert "ABC-12345" not in serialized
    assert "Policy" not in serialized


def test_shadow_empty_candidates_comparison_modes():
    representation = _representation_from_words([["No", "label", "here"]])

    missing = shadow.observe_policy_number_shadow(
        b"safe-test-pdf",
        {"policy": {"policy_number": "ABC-12345"}},
        compare=True,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert missing.candidate_count == 0
    assert missing.resolution_status == "no_valid_candidates"
    assert missing.field_comparison == "candidate_missing"

    both = shadow.observe_policy_number_shadow(
        b"safe-test-pdf",
        {"policy": {}},
        compare=True,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert both.field_comparison == "both_missing"

    disabled = shadow.observe_policy_number_shadow(
        b"safe-test-pdf",
        {"policy": {"policy_number": "SHOULD-NOT-BE-READ"}},
        compare=False,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert disabled.field_comparison == "disabled"


def test_shadow_match_normalized_and_mismatch():
    representation = _representation_from_words([["Policy", "Number", "abc-12345"]])

    normalized = shadow.observe_policy_number_shadow(
        b"safe-test-pdf",
        {"policy": {"policy_number": "ABC-12345"}},
        compare=True,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert normalized.field_comparison == "match_normalized"

    mismatched = shadow.observe_policy_number_shadow(
        b"safe-test-pdf",
        {"policy": {"policy_number": "ZZZ-99999"}},
        compare=True,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert mismatched.field_comparison == "mismatch"


def test_shadow_idempotent_for_same_bytes():
    representation = _representation_from_words([["Policy", "Number", "ABC-12345"]])
    process = lambda _source: representation
    first = shadow.observe_policy_number_shadow(
        b"same-bytes",
        {"policy": {"policy_number": "ABC-12345"}},
        compare=True,
        process=process,
        emit=lambda *_args, **_kwargs: None,
    )
    second = shadow.observe_policy_number_shadow(
        b"same-bytes",
        {"policy": {"policy_number": "ABC-12345"}},
        compare=True,
        process=process,
        emit=lambda *_args, **_kwargs: None,
    )
    assert first.status == second.status == "success"
    assert first.candidate_count == second.candidate_count
    assert first.valid_candidate_count == second.valid_candidate_count
    assert first.distinct_normalized_count == second.distinct_normalized_count
    assert first.resolution_status == second.resolution_status
    assert first.field_comparison == second.field_comparison
    assert first.configuration_fingerprint == second.configuration_fingerprint


def test_shadow_contains_processing_and_telemetry_failures():
    outcome = shadow.observe_policy_number_shadow(
        b"document text and policy POL-123456",
        {"policy": {"policy_number": "POL-123456"}},
        compare=True,
        process=lambda _source: (_ for _ in ()).throw(
            RuntimeError("policy POL-123456 must not be logged")
        ),
        emit=lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("log down")),
    )
    assert outcome.status == "failure"
    assert outcome.failure_code == shadow.POLICY_NUMBER_SHADOW_FAILED

    emitted: list[dict] = []
    outcome = shadow.observe_policy_number_shadow(
        b"document text and policy POL-123456",
        {"policy": {"policy_number": "POL-123456"}},
        compare=True,
        process=lambda _source: (_ for _ in ()).throw(ValueError("unsafe error")),
        emit=lambda _name, **kwargs: emitted.append(kwargs),
    )
    assert emitted == [
        {
            "status": "failure",
            "duration_ms": outcome.duration_ms,
            "metadata": {
                "mode": "shadow",
                "stage": "shadow",
                "failure_code": "policy_number_shadow_failed",
                "provider_call_count": 0,
                "retry_count": 0,
                "token_count": 0,
                "estimated_cost_usd": 0.0,
            },
        }
    ]
    assert "POL-123456" not in str(emitted)


def test_shadow_takes_no_session_and_no_orm():
    params = inspect.signature(shadow.observe_policy_number_shadow).parameters
    assert "session" not in params
    source = inspect.getsource(shadow.observe_policy_number_shadow)
    assert "session" not in source
    assert "query(" not in source
    assert "commit(" not in source


def test_extraction_service_disabled_never_calls_policy_number_shadow(monkeypatch):
    import core.extraction_service as extraction_service

    result = ({"policy": {"policy_number": "ABC"}}, {"usage": 1}, None)
    policy_calls: list[object] = []
    monkeypatch.setattr(extraction_service, "process_pdf", lambda *_a, **_k: result)
    service = ExtractionService(
        object(),
        policy_number_shadow_runner=lambda *args, **kwargs: policy_calls.append(
            (args, kwargs)
        ),
    )
    assert service.process_pdf(b"document", "key") is result
    assert policy_calls == []


def test_extraction_service_shadows_once_and_preserves_baseline_tuple(monkeypatch):
    import core.extraction_service as extraction_service

    result = ({"policy": {"policy_number": "ABC-12345"}}, {"usage": 1}, None)
    calls = {"baseline": 0, "policy": 0}
    monkeypatch.setattr(
        extraction_service,
        "process_pdf",
        lambda *_a, **_k: calls.__setitem__("baseline", calls["baseline"] + 1) or result,
    )
    service = ExtractionService(
        object(),
        candidate_generation_mode="shadow",
        shadow_field_comparison_mode="shadow",
        policy_number_shadow_runner=lambda *_a, **_k: calls.__setitem__(
            "policy", calls["policy"] + 1
        ),
    )
    assert service.process_pdf(b"document", "key") is result
    assert calls == {"baseline": 1, "policy": 1}


def test_extraction_service_skips_on_baseline_error_and_contains_shadow_raise(
    monkeypatch,
):
    import core.extraction_service as extraction_service

    error_result = (None, {"usage": 1}, "baseline failed")
    monkeypatch.setattr(extraction_service, "process_pdf", lambda *_a, **_k: error_result)
    no_shadow = ExtractionService(
        object(),
        candidate_generation_mode="shadow",
        policy_number_shadow_runner=lambda *_a, **_k: pytest.fail("shadowed"),
    )
    assert no_shadow.process_pdf(b"document", "key") is error_result

    success_result = ({"baseline": True}, {}, None)
    monkeypatch.setattr(
        extraction_service, "process_pdf", lambda *_a, **_k: success_result
    )
    failed_shadow = ExtractionService(
        object(),
        candidate_generation_mode="shadow",
        policy_number_shadow_runner=lambda *_a, **_k: (_ for _ in ()).throw(
            RuntimeError("shadow failed")
        ),
    )
    assert failed_shadow.process_pdf(b"document", "key") is success_result


def test_mode_configuration_and_streamlit_ignore_session_state(monkeypatch):
    assert RuntimeSettings.from_env({}).candidate_generation_mode == "disabled"
    assert RuntimeSettings.from_env({}).shadow_field_comparison_mode == "disabled"
    assert (
        RuntimeSettings.from_env({"CANDIDATE_GENERATION_MODE": " SHADOW "}).candidate_generation_mode
        == "shadow"
    )
    assert (
        RuntimeSettings.from_env(
            {"SHADOW_FIELD_COMPARISON_MODE": "shadow"}
        ).shadow_field_comparison_mode
        == "shadow"
    )
    with pytest.raises(ValueError, match="CANDIDATE_GENERATION_MODE"):
        resolve_candidate_generation_mode({"CANDIDATE_GENERATION_MODE": "enabled"})
    with pytest.raises(ValueError, match="SHADOW_FIELD_COMPARISON_MODE"):
        resolve_shadow_field_comparison_mode({"SHADOW_FIELD_COMPARISON_MODE": "on"})

    monkeypatch.delenv("CANDIDATE_GENERATION_MODE", raising=False)
    monkeypatch.delenv("SHADOW_FIELD_COMPARISON_MODE", raising=False)
    fake_st = SimpleNamespace(
        session_state={
            "CANDIDATE_GENERATION_MODE": "shadow",
            "SHADOW_FIELD_COMPARISON_MODE": "shadow",
        },
        secrets={
            "CANDIDATE_GENERATION_MODE": "disabled",
            "SHADOW_FIELD_COMPARISON_MODE": "disabled",
        },
    )
    settings = runtime_settings_from_streamlit(fake_st)
    assert settings.candidate_generation_mode == "disabled"
    assert settings.shadow_field_comparison_mode == "disabled"
    fake_st.secrets["CANDIDATE_GENERATION_MODE"] = "shadow"
    fake_st.secrets["SHADOW_FIELD_COMPARISON_MODE"] = "shadow"
    settings = runtime_settings_from_streamlit(fake_st)
    assert settings.candidate_generation_mode == "shadow"
    assert settings.shadow_field_comparison_mode == "shadow"


def test_runtime_and_job_executor_propagate_modes(mock_db_session, monkeypatch):
    runtime = AppRuntime(
        engine=mock_db_session.get_bind(),
        settings=RuntimeSettings(
            candidate_generation_mode="shadow",
            shadow_field_comparison_mode="shadow",
        ),
    )
    extraction = runtime.extraction(mock_db_session)
    assert extraction.candidate_generation_mode == "shadow"
    assert extraction.shadow_field_comparison_mode == "shadow"
    executor = runtime.extraction_job_executor()
    assert executor.candidate_generation_mode == "shadow"
    assert executor.shadow_field_comparison_mode == "shadow"

    import core.application.extraction_jobs as extraction_jobs

    received: dict[str, object] = {}

    class FakeExtractionService:
        def __init__(self, session, **kwargs) -> None:
            received["session"] = session
            received.update(kwargs)

        def process_pdf(self, *_args, **_kwargs):
            return (None, {}, None)

    monkeypatch.setattr(extraction_jobs, "ExtractionService", FakeExtractionService)
    executor._run_extraction(
        mock_db_session,
        b"document",
        force_refresh=False,
        user_policy_type=None,
        correlation_id="not-logged-here",
    )
    assert received["session"] is mock_db_session
    assert received["candidate_generation_mode"] == "shadow"
    assert received["shadow_field_comparison_mode"] == "shadow"


def test_configuration_fingerprint_is_stable_sha256():
    assert re.fullmatch(r"[0-9a-f]{64}", CONFIGURATION_FINGERPRINT)
    assert CONFIGURATION_FINGERPRINT == hashlib.sha256(
        (
            "policy_number_label_extractor|1.0.0|"
            "labels=policy number|policy no|policy #|policy num|"
            "charset=A-Z0-9-/. space|"
            "normalize=strip-upper-collapse-ws|"
            "validate_len=5-30"
        ).encode("utf-8")
    ).hexdigest()


def test_source_document_input_still_validates_sha(monkeypatch):
    # Smoke that injected process path still builds a valid SourceDocumentInput.
    seen: list[SourceDocumentInput] = []

    def process(source_input: SourceDocumentInput) -> DocumentRepresentation:
        seen.append(source_input)
        return _representation_from_words([["Policy", "Number", "ABC-12345"]])

    shadow.observe_policy_number_shadow(
        b"safe-test-pdf",
        {"policy": {"policy_number": "ABC-12345"}},
        compare=False,
        process=process,
        emit=lambda *_a, **_k: None,
    )
    assert len(seen) == 1
    assert seen[0].source.sha256 == hashlib.sha256(b"safe-test-pdf").hexdigest()
