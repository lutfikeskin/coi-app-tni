from __future__ import annotations

import hashlib
import inspect
import re

import pytest

from core.application import form_number_shadow as shadow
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
from modules.extraction.form_number_candidates import (
    CONFIGURATION_FINGERPRINT,
    FORM_NUMBER_FIELD,
    extract_form_number_candidates,
    normalize_form_number,
    resolve_form_number_candidates,
    validate_form_number_candidate,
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

_FIXTURE_LEAK_STRINGS = ("CA 20 01", "CA2001", "CA 99 10 03 06", "CA20-01")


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


@pytest.mark.parametrize(
    "value,expected",
    [
        ("CA 20 01", "CA 20 01"),
        ("  ca   20  01  ", "CA 20 01"),
        ("CA2001", "CA2001"),
        ("CA20-01", "CA20-01"),
        ("CA 99 10 03 06", "CA 99 10 03 06"),
        ("null", ""),
        ("", ""),
        ("N/A", ""),
        ("-", ""),
        ("Schedule", ""),
        ("FORM", ""),
        ("20 01!", ""),
    ],
)
def test_normalize_form_number(value, expected):
    assert normalize_form_number(value) == expected


def test_extract_validate_resolve_success_path():
    representation = _representation_from_words(
        [["Form", "CA", "20", "01", "Named", "Insured"]]
    )
    candidates = extract_form_number_candidates(representation)
    assert len(candidates) == 1
    assert candidates[0].field_name == FORM_NUMBER_FIELD
    assert candidates[0].value == "CA 20 01"
    _assert_evidence_resolves(representation, candidates[0])

    validations = tuple(validate_form_number_candidate(item) for item in candidates)
    assert validations[0].valid is True
    assert validations[0].reason_code == "parseable_form_number"

    resolution = resolve_form_number_candidates(validations)
    assert resolution.reason_code == "single_normalized_value"
    assert resolution.selected is not None
    assert resolution.selected.value == "CA 20 01"


@pytest.mark.parametrize(
    "words",
    [
        ["Form", "Number", "CA", "20", "01"],
        ["Form", "No", "CA", "20", "01"],
        ["Form", "#", "CA", "20", "01"],
        ["Form", "CA", "20", "01"],
    ],
)
def test_approved_label_phrases_extract_identifier_span(words):
    representation = _representation_from_words([words])
    candidates = extract_form_number_candidates(representation)
    assert len(candidates) == 1
    assert candidates[0].value == "CA 20 01"


def test_edition_suffix_included_within_token_budget():
    representation = _representation_from_words(
        [["Form", "CA", "99", "10", "03", "06"]]
    )
    candidates = extract_form_number_candidates(representation)
    assert len(candidates) == 1
    assert candidates[0].value == "CA 99 10 03 06"
    assert normalize_form_number(candidates[0].value) == "CA 99 10 03 06"


@pytest.mark.parametrize(
    "words,expected",
    [
        (["Form#", "CA2001"], "CA2001"),
        (["formno", "CA20-01"], "CA20-01"),
        (["formnumber", "CA", "20", "01"], "CA 20 01"),
        (["form", "CA2001"], "CA2001"),
    ],
)
def test_compacted_labels_and_compacted_values_extract(words, expected):
    representation = _representation_from_words([words])
    candidates = extract_form_number_candidates(representation)
    assert len(candidates) == 1
    assert candidates[0].value == expected


def test_reject_name_like_span_after_form_label():
    representation = _representation_from_words(
        [["Form", "Schedule", "of", "Forms"]]
    )
    candidates = extract_form_number_candidates(representation)
    assert candidates == ()
    resolution = resolve_form_number_candidates(())
    assert resolution.reason_code == "no_valid_candidates"


def test_extract_empty_when_no_label():
    representation = _representation_from_words([["Named", "Insured", "Acme", "Corp"]])
    candidates = extract_form_number_candidates(representation)
    assert candidates == ()
    resolution = resolve_form_number_candidates(())
    assert resolution.reason_code == "no_valid_candidates"
    assert resolution.selected is None


def test_bare_unlabeled_form_id_yields_zero_candidates():
    representation = _representation_from_words([["CA", "20", "01", "extra", "text"]])
    candidates = extract_form_number_candidates(representation)
    assert candidates == ()


def test_multiple_distinct_forms_resolve_as_multiple_expected():
    representation = _representation_from_words(
        [
            ["Form", "Number", "CA", "20", "01"],
            ["Form", "No", "CA", "99", "10"],
        ]
    )
    candidates = extract_form_number_candidates(representation)
    assert len(candidates) == 2
    validations = tuple(validate_form_number_candidate(item) for item in candidates)
    resolution = resolve_form_number_candidates(validations)
    assert resolution.reason_code == "resolution.multiple_expected"
    assert resolution.selected is None
    assert sum(1 for item in validations if item.valid) == 2
    assert shadow._resolution_status(resolution) == "multiple_expected"

    emitted: list[tuple[str, dict]] = []
    outcome = shadow.observe_form_number_shadow(
        b"safe-test-pdf",
        {"endorsement": {"endorsement_form_number": "CA 20 01"}},
        compare=True,
        process=lambda source: (
            representation
            if source.content == b"safe-test-pdf"
            else (_ for _ in ()).throw(AssertionError("unexpected bytes"))
        ),
        emit=lambda name, **kwargs: emitted.append((name, kwargs)),
    )
    assert outcome.status == "success"
    assert outcome.resolution_status == "multiple_expected"
    assert outcome.resolution_reason_code == "resolution.multiple_expected"
    assert emitted[0][1]["metadata"]["resolution_status"] == "multiple_expected"


def test_duplicate_normalized_values_dedupe_to_single_resolution():
    representation = _representation_from_words(
        [
            ["Form", "Number", "CA", "20", "01"],
            ["Form", "No", "ca", "20", "01"],
        ]
    )
    candidates = extract_form_number_candidates(representation)
    assert len(candidates) == 2
    validations = tuple(validate_form_number_candidate(item) for item in candidates)
    resolution = resolve_form_number_candidates(validations)
    assert resolution.reason_code == "single_normalized_value"
    assert resolution.selected is not None


def test_validation_reason_codes():
    empty = FieldCandidate(FORM_NUMBER_FIELD, "", "test", ("page=1;word=0",))
    nullish = FieldCandidate(FORM_NUMBER_FIELD, "N/A", "test", ("page=1;word=0",))
    bad = FieldCandidate(FORM_NUMBER_FIELD, "Schedule!!!", "test", ("page=1;word=0",))
    letters = FieldCandidate(FORM_NUMBER_FIELD, "FORM", "test", ("page=1;word=0",))
    good = FieldCandidate(FORM_NUMBER_FIELD, "CA 20 01", "test", ("page=1;word=0",))
    assert validate_form_number_candidate(empty).reason_code == "empty_value"
    assert validate_form_number_candidate(nullish).reason_code == "empty_value"
    assert validate_form_number_candidate(bad).reason_code == "invalid_characters"
    assert validate_form_number_candidate(letters).reason_code == "invalid_characters"
    assert validate_form_number_candidate(good).reason_code == "parseable_form_number"


def test_shadow_success_allowlists_telemetry_and_match_exact():
    representation = _representation_from_words(
        [["Form", "CA", "20", "01"]],
        configuration_fingerprint=CONFIGURATION_FINGERPRINT,
    )
    emitted: list[tuple[str, dict]] = []

    outcome = shadow.observe_form_number_shadow(
        b"safe-test-pdf",
        {"endorsement": {"endorsement_form_number": "CA 20 01"}},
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
    assert emitted[0][0] == "form_number_shadow_observed"
    metadata = emitted[0][1]["metadata"]
    assert set(metadata) == _SUCCESS_METADATA_KEYS
    serialized = str(metadata)
    for leak in _FIXTURE_LEAK_STRINGS:
        assert leak not in serialized
    assert "endorsement_form_number" not in serialized


def test_shadow_empty_candidates_comparison_modes():
    representation = _representation_from_words([["No", "label", "here"]])

    missing = shadow.observe_form_number_shadow(
        b"safe-test-pdf",
        {"endorsement": {"endorsement_form_number": "CA 20 01"}},
        compare=True,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert missing.candidate_count == 0
    assert missing.resolution_status == "no_valid_candidates"
    assert missing.field_comparison == "candidate_missing"

    both = shadow.observe_form_number_shadow(
        b"safe-test-pdf",
        {"endorsement": {}},
        compare=True,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert both.field_comparison == "both_missing"

    disabled = shadow.observe_form_number_shadow(
        b"safe-test-pdf",
        {"endorsement": {"endorsement_form_number": "SHOULD-NOT-BE-READ"}},
        compare=False,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert disabled.field_comparison == "disabled"


def test_shadow_match_normalized_and_mismatch():
    representation = _representation_from_words([["Form", "CA", "20", "01"]])

    normalized = shadow.observe_form_number_shadow(
        b"safe-test-pdf",
        {"endorsement": {"endorsement_form_number": "  ca   20  01  "}},
        compare=True,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert normalized.field_comparison == "match_normalized"

    mismatched = shadow.observe_form_number_shadow(
        b"safe-test-pdf",
        {"endorsement": {"endorsement_form_number": "CA 99 10"}},
        compare=True,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert mismatched.field_comparison == "mismatch"


def test_shadow_non_endorsement_baseline_is_baseline_missing():
    representation = _representation_from_words([["Form", "CA", "20", "01"]])
    outcome = shadow.observe_form_number_shadow(
        b"safe-test-pdf",
        {"policy": {"policy_number": "ABC123"}},
        compare=True,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert outcome.field_comparison == "baseline_missing"


def test_shadow_ignores_compliance_form_id_path():
    representation = _representation_from_words([["Form", "CA", "20", "01"]])
    outcome = shadow.observe_form_number_shadow(
        b"safe-test-pdf",
        {
            "compliance": {
                "doc_endorsements": [{"form_id": "CA 20 01"}],
            }
        },
        compare=True,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert outcome.field_comparison == "baseline_missing"


def test_shadow_idempotent_for_same_bytes():
    representation = _representation_from_words([["Form", "CA", "20", "01"]])
    process = lambda _source: representation
    first = shadow.observe_form_number_shadow(
        b"same-bytes",
        {"endorsement": {"endorsement_form_number": "CA 20 01"}},
        compare=True,
        process=process,
        emit=lambda *_args, **_kwargs: None,
    )
    second = shadow.observe_form_number_shadow(
        b"same-bytes",
        {"endorsement": {"endorsement_form_number": "CA 20 01"}},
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
    outcome = shadow.observe_form_number_shadow(
        b"document text and form CA 20 01",
        {"endorsement": {"endorsement_form_number": "CA 20 01"}},
        compare=True,
        process=lambda _source: (_ for _ in ()).throw(
            RuntimeError("form CA 20 01 must not be logged")
        ),
        emit=lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("log down")),
    )
    assert outcome.status == "failure"
    assert outcome.failure_code == shadow.FORM_NUMBER_SHADOW_FAILED

    emitted: list[dict] = []
    outcome = shadow.observe_form_number_shadow(
        b"document text and form CA 20 01",
        {"endorsement": {"endorsement_form_number": "CA 20 01"}},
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
                "failure_code": "form_number_shadow_failed",
                "provider_call_count": 0,
                "retry_count": 0,
                "token_count": 0,
                "estimated_cost_usd": 0.0,
            },
        }
    ]
    serialized = str(emitted)
    for leak in _FIXTURE_LEAK_STRINGS:
        assert leak not in serialized


def test_shadow_takes_no_session_and_no_orm():
    params = inspect.signature(shadow.observe_form_number_shadow).parameters
    assert "session" not in params
    source = inspect.getsource(shadow.observe_form_number_shadow)
    assert "session" not in source
    assert "query(" not in source
    assert "commit(" not in source


def test_modules_extraction_has_no_application_import():
    import modules.extraction.form_number_candidates as module

    source = inspect.getsource(module)
    assert "core.application" not in source
    assert "from utils" not in source
    assert "import utils" not in source


def test_extraction_service_disabled_never_calls_form_number_shadow(monkeypatch):
    import core.extraction_service as extraction_service

    result = (
        {"endorsement": {"endorsement_form_number": "CA 20 01"}},
        {"usage": 1},
        None,
    )
    form_calls: list[object] = []
    monkeypatch.setattr(extraction_service, "process_pdf", lambda *_a, **_k: result)
    service = ExtractionService(
        object(),
        form_number_shadow_runner=lambda *args, **kwargs: form_calls.append(
            (args, kwargs)
        ),
    )
    assert service.process_pdf(b"document", "key") is result
    assert form_calls == []


def test_extraction_service_shadows_once_and_preserves_baseline_tuple(monkeypatch):
    import core.extraction_service as extraction_service

    result = (
        {"endorsement": {"endorsement_form_number": "CA 20 01"}},
        {"usage": 1},
        None,
    )
    calls = {"baseline": 0, "form": 0}
    monkeypatch.setattr(
        extraction_service,
        "process_pdf",
        lambda *_a, **_k: calls.__setitem__("baseline", calls["baseline"] + 1) or result,
    )
    service = ExtractionService(
        object(),
        candidate_generation_mode="shadow",
        shadow_field_comparison_mode="shadow",
        form_number_shadow_runner=lambda *_a, **_k: calls.__setitem__(
            "form", calls["form"] + 1
        ),
    )
    assert service.process_pdf(b"document", "key") is result
    assert calls == {"baseline": 1, "form": 1}


def test_extraction_service_skips_on_baseline_error_and_contains_shadow_raise(
    monkeypatch,
):
    import core.extraction_service as extraction_service

    error_result = (None, {"usage": 1}, "baseline failed")
    monkeypatch.setattr(extraction_service, "process_pdf", lambda *_a, **_k: error_result)
    no_shadow = ExtractionService(
        object(),
        candidate_generation_mode="shadow",
        form_number_shadow_runner=lambda *_a, **_k: pytest.fail("shadowed"),
    )
    assert no_shadow.process_pdf(b"document", "key") is error_result

    success_result = ({"baseline": True}, {}, None)
    monkeypatch.setattr(
        extraction_service, "process_pdf", lambda *_a, **_k: success_result
    )
    failed_shadow = ExtractionService(
        object(),
        candidate_generation_mode="shadow",
        form_number_shadow_runner=lambda *_a, **_k: (_ for _ in ()).throw(
            RuntimeError("shadow failed")
        ),
    )
    assert failed_shadow.process_pdf(b"document", "key") is success_result


def test_configuration_fingerprint_is_stable_sha256():
    assert re.fullmatch(r"[0-9a-f]{64}", CONFIGURATION_FINGERPRINT)
    assert CONFIGURATION_FINGERPRINT == hashlib.sha256(
        (
            "form_number_label_extractor|1.0.0|"
            "labels=form number|form no|form #|form|"
            "span=1-6-identifier-tokens|"
            "normalize=strip-nullish-upper-collapse-ws-identifier|"
            "validate=parseable-form-number"
        ).encode("utf-8")
    ).hexdigest()


def test_source_document_input_still_validates_sha():
    seen: list[SourceDocumentInput] = []

    def process(source_input: SourceDocumentInput) -> DocumentRepresentation:
        seen.append(source_input)
        return _representation_from_words([["Form", "CA", "20", "01"]])

    shadow.observe_form_number_shadow(
        b"safe-test-pdf",
        {"endorsement": {"endorsement_form_number": "CA 20 01"}},
        compare=False,
        process=process,
        emit=lambda *_a, **_k: None,
    )
    assert len(seen) == 1
    assert seen[0].source.sha256 == hashlib.sha256(b"safe-test-pdf").hexdigest()
