from __future__ import annotations

import hashlib
import inspect
import re

import pytest

from core.application import insured_name_shadow as shadow
from core.application.extraction_corrections import canonical_field_value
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
from modules.extraction.insured_name_candidates import (
    CONFIGURATION_FINGERPRINT,
    INSURED_NAME_FIELD,
    extract_insured_name_candidates,
    normalize_insured_name,
    resolve_insured_name,
    validate_insured_name_candidate,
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

_FIXTURE_NAME_FRAGMENTS = (
    "John Smith",
    "john smith",
    "ACME TRUCKING",
    "Jane Doe",
    "Smith Trucking",
)


def _word(page: int, order: int, text: str, left: float = 0.1) -> DocumentRegion:
    left = max(0.0, min(left, 0.98))
    right = min(left + 0.02, 1.0)
    return DocumentRegion(
        page_number=page,
        kind="word",
        bounds=(left, 0.1, right, 0.2),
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
        step = 0.9 / max(len(words), 1)
        regions = tuple(
            _word(page_index, order, text, left=0.05 + order * step)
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


def test_normalize_insured_name_aligns_with_canonical_field_value():
    fixtures = (
        "John Smith",
        "John   Smith",
        "john smith",
        "  ACME TRUCKING LLC  ",
        "O'Brien & Sons",
        "",
        "A",
    )
    for value in fixtures:
        assert normalize_insured_name(value) == canonical_field_value(
            "insured_name", value
        )


def test_extract_validate_resolve_success_path():
    representation = _representation_from_words(
        [["Named", "Insured:", "John", "Smith", "Policy", "Number"]]
    )
    candidates = extract_insured_name_candidates(representation)
    assert len(candidates) == 1
    assert candidates[0].field_name == INSURED_NAME_FIELD
    assert candidates[0].value == "John Smith"
    _assert_evidence_resolves(representation, candidates[0])

    validations = tuple(validate_insured_name_candidate(item) for item in candidates)
    assert validations[0].valid is True
    assert validations[0].reason_code == "parseable_name"

    resolution = resolve_insured_name(validations)
    assert resolution.reason_code == "single_normalized_value"
    assert resolution.selected is not None
    assert resolution.selected.value == "John Smith"


def test_extract_multi_token_with_llc_suffix():
    representation = _representation_from_words(
        [["Insured", "Name:", "ACME", "TRUCKING", "LLC"]]
    )
    candidates = extract_insured_name_candidates(representation)
    assert len(candidates) == 1
    assert candidates[0].value == "ACME TRUCKING LLC"


def test_extract_named_insured_and_insured_name_and_compacted_labels():
    named = _representation_from_words([["Named", "Insured", "Jane", "Doe"]])
    assert extract_insured_name_candidates(named)[0].value == "Jane Doe"

    insured_name = _representation_from_words([["Insured", "Name", "Jane", "Doe"]])
    assert extract_insured_name_candidates(insured_name)[0].value == "Jane Doe"

    compacted = _representation_from_words([["NamedInsured:", "Jane", "Doe"]])
    assert extract_insured_name_candidates(compacted)[0].value == "Jane Doe"

    compacted_alt = _representation_from_words([["InsuredName", "Jane", "Doe"]])
    assert extract_insured_name_candidates(compacted_alt)[0].value == "Jane Doe"


def test_bare_insured_is_not_a_label():
    bare = _representation_from_words([["Insured", "John", "Smith"]])
    assert extract_insured_name_candidates(bare) == ()


def test_dba_stops_before_inclusion():
    representation = _representation_from_words(
        [["Named", "Insured", "John", "Smith", "DBA", "Smith", "Trucking"]]
    )
    candidates = extract_insured_name_candidates(representation)
    assert len(candidates) == 1
    assert candidates[0].value == "John Smith"


def test_stop_at_address():
    representation = _representation_from_words(
        [["Named", "Insured", "Jane", "Doe", "Address", "123", "Main"]]
    )
    candidates = extract_insured_name_candidates(representation)
    assert len(candidates) == 1
    assert candidates[0].value == "Jane Doe"


def test_extract_empty_when_no_label():
    representation = _representation_from_words([["Policy", "Number", "ABC123"]])
    candidates = extract_insured_name_candidates(representation)
    assert candidates == ()
    resolution = resolve_insured_name(())
    assert resolution.reason_code == "no_valid_candidates"
    assert resolution.selected is None


def test_max_value_tokens_truncated_at_eight():
    words = ["Named", "Insured"] + [f"Token{i}" for i in range(1, 12)]
    representation = _representation_from_words([words])
    candidates = extract_insured_name_candidates(representation)
    assert len(candidates) == 1
    assert candidates[0].value == " ".join(f"Token{i}" for i in range(1, 9))
    assert len(candidates[0].value.split()) == 8


def test_conflicting_candidates_are_preserved():
    representation = _representation_from_words(
        [
            ["Named", "Insured", "John", "Smith"],
            ["Insured", "Name", "Jane", "Doe"],
        ]
    )
    candidates = extract_insured_name_candidates(representation)
    assert len(candidates) == 2
    validations = tuple(validate_insured_name_candidate(item) for item in candidates)
    resolution = resolve_insured_name(validations)
    assert resolution.reason_code == "conflicting_candidates"
    assert resolution.selected is None
    assert sum(1 for item in validations if item.valid) == 2


def test_duplicate_normalized_values_dedupe_to_single_resolution():
    representation = _representation_from_words(
        [
            ["Named", "Insured", "John", "Smith"],
            ["Insured", "Name", "JOHN", "SMITH"],
        ]
    )
    candidates = extract_insured_name_candidates(representation)
    assert len(candidates) == 2
    validations = tuple(validate_insured_name_candidate(item) for item in candidates)
    resolution = resolve_insured_name(validations)
    assert resolution.reason_code == "single_normalized_value"
    assert resolution.selected is not None
    assert normalize_insured_name(str(resolution.selected.value)) == "john smith"


def test_validation_reason_codes():
    ok = FieldCandidate(INSURED_NAME_FIELD, "John Smith", "test", ("page=1;word=0",))
    empty = FieldCandidate(INSURED_NAME_FIELD, "   ", "test", ("page=1;word=0",))
    short = FieldCandidate(INSURED_NAME_FIELD, "A", "test", ("page=1;word=0",))
    long = FieldCandidate(
        INSURED_NAME_FIELD, "X" * 121, "test", ("page=1;word=0",)
    )
    bad = FieldCandidate(INSURED_NAME_FIELD, "John@Smith", "test", ("page=1;word=0",))
    assert validate_insured_name_candidate(ok).reason_code == "parseable_name"
    assert validate_insured_name_candidate(empty).reason_code == "empty_value"
    assert validate_insured_name_candidate(short).reason_code == "too_short"
    assert validate_insured_name_candidate(long).reason_code == "too_long"
    assert validate_insured_name_candidate(bad).reason_code == "implausible_charset"
    assert validate_insured_name_candidate(short).valid is False


def test_label_with_empty_value_yields_no_candidate():
    representation = _representation_from_words([["Named", "Insured", "Address", "123"]])
    assert extract_insured_name_candidates(representation) == ()


def test_shadow_success_allowlists_telemetry_and_match_exact():
    representation = _representation_from_words(
        [["Named", "Insured", "John", "Smith"]],
        configuration_fingerprint=CONFIGURATION_FINGERPRINT,
    )
    emitted: list[tuple[str, dict]] = []

    outcome = shadow.observe_insured_name_shadow(
        b"safe-test-pdf",
        {"policy": {"insured_name": "John Smith"}},
        compare=True,
        process=lambda source: (
            representation
            if source.content == b"safe-test-pdf"
            else (_ for _ in ()).throw(AssertionError("unexpected bytes"))
        ),
        emit=lambda name, **kwargs: emitted.append((name, kwargs)),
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
    assert emitted[0][0] == "insured_name_shadow_observed"
    metadata = emitted[0][1]["metadata"]
    assert set(metadata) == _SUCCESS_METADATA_KEYS
    serialized = str(metadata)
    for fragment in _FIXTURE_NAME_FRAGMENTS:
        assert fragment not in serialized
    assert "Named" not in serialized
    assert "Insured" not in serialized


def test_shadow_empty_candidates_comparison_modes():
    representation = _representation_from_words([["No", "label", "here"]])

    missing = shadow.observe_insured_name_shadow(
        b"safe-test-pdf",
        {"policy": {"insured_name": "John Smith"}},
        compare=True,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert missing.candidate_count == 0
    assert missing.resolution_status == "no_valid_candidates"
    assert missing.field_comparison == "candidate_missing"

    both = shadow.observe_insured_name_shadow(
        b"safe-test-pdf",
        {"policy": {}},
        compare=True,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert both.field_comparison == "both_missing"

    disabled = shadow.observe_insured_name_shadow(
        b"safe-test-pdf",
        {"policy": {"insured_name": "SHOULD-NOT-BE-READ"}},
        compare=False,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert disabled.field_comparison == "disabled"


def test_shadow_match_normalized_and_mismatch():
    representation = _representation_from_words(
        [["Named", "Insured", "John", "Smith"]]
    )

    # Candidate raw is "John Smith"; baseline differs only by case → normalized match.
    normalized = shadow.observe_insured_name_shadow(
        b"safe-test-pdf",
        {"policy": {"insured_name": "john smith"}},
        compare=True,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert normalized.field_comparison == "match_normalized"

    mismatched = shadow.observe_insured_name_shadow(
        b"safe-test-pdf",
        {"policy": {"insured_name": "Jane Doe"}},
        compare=True,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert mismatched.field_comparison == "mismatch"


def test_shadow_idempotent_for_same_bytes():
    representation = _representation_from_words(
        [["Named", "Insured", "John", "Smith"]]
    )
    process = lambda _source: representation
    first = shadow.observe_insured_name_shadow(
        b"same-bytes",
        {"policy": {"insured_name": "John Smith"}},
        compare=True,
        process=process,
        emit=lambda *_args, **_kwargs: None,
    )
    second = shadow.observe_insured_name_shadow(
        b"same-bytes",
        {"policy": {"insured_name": "John Smith"}},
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


def test_same_name_on_two_pages_dedupes_to_one_distinct_value():
    representation = _representation_from_words(
        [
            ["Named", "Insured", "John", "Smith"],
            ["Named", "Insured", "John", "Smith"],
        ]
    )
    outcome = shadow.observe_insured_name_shadow(
        b"safe-test-pdf",
        {"policy": {"insured_name": "John Smith"}},
        compare=True,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert outcome.candidate_count == 2
    assert outcome.distinct_normalized_count == 1
    assert outcome.resolution_status == "resolved"


def test_shadow_contains_processing_and_telemetry_failures():
    outcome = shadow.observe_insured_name_shadow(
        b"document text and name John Smith",
        {"policy": {"insured_name": "John Smith"}},
        compare=True,
        process=lambda _source: (_ for _ in ()).throw(
            RuntimeError("John Smith must not be logged")
        ),
        emit=lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("log down")),
    )
    assert outcome.status == "failure"
    assert outcome.failure_code == shadow.INSURED_NAME_SHADOW_FAILED

    emitted: list[dict] = []
    outcome = shadow.observe_insured_name_shadow(
        b"document text and name John Smith",
        {"policy": {"insured_name": "John Smith"}},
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
                "failure_code": "insured_name_shadow_failed",
                "provider_call_count": 0,
                "retry_count": 0,
                "token_count": 0,
                "estimated_cost_usd": 0.0,
            },
        }
    ]
    assert "John Smith" not in str(emitted)


def test_shadow_contains_malformed_pdf_bytes():
    outcome = shadow.observe_insured_name_shadow(
        b"not-a-real-pdf",
        {"policy": {"insured_name": "John Smith"}},
        compare=True,
        emit=lambda *_args, **_kwargs: None,
    )
    assert outcome.status == "failure"
    assert outcome.failure_code == shadow.INSURED_NAME_SHADOW_FAILED


def test_shadow_takes_no_session_and_no_orm():
    params = inspect.signature(shadow.observe_insured_name_shadow).parameters
    assert "session" not in params
    source = inspect.getsource(shadow.observe_insured_name_shadow)
    assert "session" not in source
    assert "query(" not in source
    assert "commit(" not in source


def test_extraction_service_disabled_never_calls_field_shadows(monkeypatch):
    import core.extraction_service as extraction_service

    result = ({"policy": {"insured_name": "John Smith"}}, {"usage": 1}, None)
    calls: list[object] = []
    monkeypatch.setattr(extraction_service, "process_pdf", lambda *_a, **_k: result)
    service = ExtractionService(
        object(),
        policy_number_shadow_runner=lambda *args, **kwargs: calls.append(
            ("policy", args, kwargs)
        ),
        effective_date_shadow_runner=lambda *args, **kwargs: calls.append(
            ("effective", args, kwargs)
        ),
        expiration_date_shadow_runner=lambda *args, **kwargs: calls.append(
            ("expiration", args, kwargs)
        ),
        insured_name_shadow_runner=lambda *args, **kwargs: calls.append(
            ("insured", args, kwargs)
        ),
    )
    assert service.process_pdf(b"document", "key") is result
    assert calls == []


def test_extraction_service_insured_shadow_failure_preserves_baseline(monkeypatch):
    import core.extraction_service as extraction_service

    success_result = ({"baseline": True}, {}, None)
    monkeypatch.setattr(
        extraction_service, "process_pdf", lambda *_a, **_k: success_result
    )
    other_calls = {"policy": 0, "effective": 0, "expiration": 0}
    service = ExtractionService(
        object(),
        candidate_generation_mode="shadow",
        policy_number_shadow_runner=lambda *_a, **_k: other_calls.__setitem__(
            "policy", other_calls["policy"] + 1
        ),
        effective_date_shadow_runner=lambda *_a, **_k: other_calls.__setitem__(
            "effective", other_calls["effective"] + 1
        ),
        expiration_date_shadow_runner=lambda *_a, **_k: other_calls.__setitem__(
            "expiration", other_calls["expiration"] + 1
        ),
        insured_name_shadow_runner=lambda *_a, **_k: (_ for _ in ()).throw(
            RuntimeError("insured-name shadow failed")
        ),
    )
    assert service.process_pdf(b"document", "key") is success_result
    assert other_calls == {"policy": 1, "effective": 1, "expiration": 1}


def test_extraction_service_baseline_error_skips_insured_shadow(monkeypatch):
    import core.extraction_service as extraction_service

    error_result = (None, {"usage": 1}, "baseline failed")
    monkeypatch.setattr(extraction_service, "process_pdf", lambda *_a, **_k: error_result)
    service = ExtractionService(
        object(),
        candidate_generation_mode="shadow",
        policy_number_shadow_runner=lambda *_a, **_k: pytest.fail("policy shadowed"),
        effective_date_shadow_runner=lambda *_a, **_k: pytest.fail("effective shadowed"),
        expiration_date_shadow_runner=lambda *_a, **_k: pytest.fail(
            "expiration shadowed"
        ),
        insured_name_shadow_runner=lambda *_a, **_k: pytest.fail("insured shadowed"),
    )
    assert service.process_pdf(b"document", "key") is error_result


def test_extraction_service_passes_comparison_mode_to_insured_runner(monkeypatch):
    import core.extraction_service as extraction_service

    result = ({"policy": {"insured_name": "John Smith"}}, {}, None)
    monkeypatch.setattr(extraction_service, "process_pdf", lambda *_a, **_k: result)
    seen: list[tuple[tuple, dict]] = []
    service = ExtractionService(
        object(),
        candidate_generation_mode="shadow",
        shadow_field_comparison_mode="shadow",
        policy_number_shadow_runner=lambda *_a, **_k: None,
        effective_date_shadow_runner=lambda *_a, **_k: None,
        expiration_date_shadow_runner=lambda *_a, **_k: None,
        insured_name_shadow_runner=lambda *args, **kwargs: seen.append(
            (args, kwargs)
        ),
    )
    assert service.process_pdf(b"document", "key") is result
    assert len(seen) == 1
    assert seen[0][0] == (b"document", result[0])
    assert seen[0][1]["compare"] is True
    assert callable(seen[0][1]["process"])


def test_configuration_fingerprint_is_stable_sha256():
    assert re.fullmatch(r"[0-9a-f]{64}", CONFIGURATION_FINGERPRINT)
    assert CONFIGURATION_FINGERPRINT == hashlib.sha256(
        (
            "insured_name_label_extractor|1.0.0|"
            "labels=named insured|insured name|namedinsured|insuredname|"
            "max_value_tokens=8|"
            "stop=address|city|state|zip|street|mailing|mail|policy|effective|"
            "expiration|exp|carrier|underwriter|naic|form|premium|dba|trading|"
            "vehicle|garaging|coverage|limit|deductible|insured|"
            "normalize=whitespace-collapse+strip+casefold|"
            "validate_len=2-120"
        ).encode("utf-8")
    ).hexdigest()


def test_modules_extraction_has_no_application_import():
    import modules.extraction.insured_name_candidates as module

    source = inspect.getsource(module)
    assert "core.application" not in source
    assert "extraction_corrections" not in source


def test_source_document_input_still_validates_sha():
    seen: list[SourceDocumentInput] = []

    def process(source_input: SourceDocumentInput) -> DocumentRepresentation:
        seen.append(source_input)
        return _representation_from_words([["Named", "Insured", "John", "Smith"]])

    shadow.observe_insured_name_shadow(
        b"safe-test-pdf",
        {"policy": {"insured_name": "John Smith"}},
        compare=False,
        process=process,
        emit=lambda *_a, **_k: None,
    )
    assert len(seen) == 1
    assert seen[0].source.sha256 == hashlib.sha256(b"safe-test-pdf").hexdigest()
