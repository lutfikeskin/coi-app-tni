from __future__ import annotations

import hashlib
import inspect
import re

import pytest

from core.application import naic_number_shadow as shadow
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
from modules.extraction.naic_number_candidates import (
    CONFIGURATION_FINGERPRINT,
    NAIC_NUMBER_FIELD,
    extract_naic_number_candidates,
    normalize_naic_number,
    resolve_naic_number_candidates,
    validate_naic_number_candidate,
)
from utils.naic_utils import normalize_naic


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


@pytest.mark.parametrize(
    "value,expected_utils",
    [
        ("24260", "24260"),
        (" 01234 ", "01234"),
        ("1234", None),
        ("123456", None),
        ("abcde", None),
        ("null", None),
        ("", None),
        (None, None),
        ("N/A", None),
        ("-", None),
    ],
)
def test_normalize_naic_number_aligns_with_utils(value, expected_utils):
    utils_result = normalize_naic(value)
    shadow_result = normalize_naic_number(value if value is not None else "")
    if expected_utils is None:
        assert utils_result is None
        assert shadow_result == ""
    else:
        assert utils_result == expected_utils
        assert shadow_result == expected_utils


def test_extract_validate_resolve_success_path():
    representation = _representation_from_words(
        [["NAIC", "Number", "24260", "Named", "Insured"]]
    )
    candidates = extract_naic_number_candidates(representation)
    assert len(candidates) >= 1
    assert candidates[0].field_name == NAIC_NUMBER_FIELD
    assert candidates[0].value == "24260"
    _assert_evidence_resolves(representation, candidates[0])

    validations = tuple(validate_naic_number_candidate(item) for item in candidates)
    assert validations[0].valid is True
    assert validations[0].reason_code == "parseable_naic"

    resolution = resolve_naic_number_candidates(validations)
    assert resolution.reason_code == "single_normalized_value"
    assert resolution.selected is not None
    assert resolution.selected.value == "24260"


@pytest.mark.parametrize(
    "words",
    [
        ["NAIC", "#", "24260"],
        ["NAIC", "No", "24260"],
        ["NAIC", "Num", "24260"],
        ["NAIC", "Number", "24260"],
        ["NAIC", "24260"],
    ],
)
def test_approved_label_phrases_extract_adjacent_token(words):
    representation = _representation_from_words([words])
    candidates = extract_naic_number_candidates(representation)
    assert len(candidates) == 1
    assert candidates[0].value == "24260"


def test_leading_zeros_preserved():
    representation = _representation_from_words([["NAIC", "01234"]])
    candidates = extract_naic_number_candidates(representation)
    assert candidates[0].value == "01234"
    assert normalize_naic_number(candidates[0].value) == "01234"
    validations = tuple(validate_naic_number_candidate(item) for item in candidates)
    resolution = resolve_naic_number_candidates(validations)
    assert resolution.reason_code == "single_normalized_value"
    assert resolution.selected is not None
    assert resolution.selected.value == "01234"


@pytest.mark.parametrize(
    "words",
    [
        ["NAIC#", "24260"],
        ["naicno", "24260"],
        ["naicnum", "24260"],
        ["naicnumber", "24260"],
        ["naic", "24260"],
    ],
)
def test_compacted_labels_extract(words):
    representation = _representation_from_words([words])
    candidates = extract_naic_number_candidates(representation)
    assert len(candidates) == 1
    assert candidates[0].value == "24260"


def test_extract_empty_when_no_label():
    representation = _representation_from_words([["Named", "Insured", "Acme", "Corp"]])
    candidates = extract_naic_number_candidates(representation)
    assert candidates == ()
    resolution = resolve_naic_number_candidates(())
    assert resolution.reason_code == "no_valid_candidates"
    assert resolution.selected is None


def test_bare_digits_unlabeled_yield_zero_candidates():
    representation = _representation_from_words([["24260", "extra", "text"]])
    candidates = extract_naic_number_candidates(representation)
    assert candidates == ()


def test_no_registry_inference_from_carrier_text():
    representation = _representation_from_words(
        [["Carrier", "Progressive", "Underwriter", "United", "Financial"]]
    )
    candidates = extract_naic_number_candidates(representation)
    assert candidates == ()


def test_conflicting_candidates_are_preserved():
    representation = _representation_from_words(
        [
            ["NAIC", "Number", "24260"],
            ["NAIC", "No", "37923"],
        ]
    )
    candidates = extract_naic_number_candidates(representation)
    assert len(candidates) == 2
    validations = tuple(validate_naic_number_candidate(item) for item in candidates)
    resolution = resolve_naic_number_candidates(validations)
    assert resolution.reason_code == "conflicting_candidates"
    assert resolution.selected is None
    assert sum(1 for item in validations if item.valid) == 2


def test_duplicate_normalized_values_dedupe_to_single_resolution():
    representation = _representation_from_words(
        [
            ["NAIC", "Number", "24260"],
            ["NAIC", "Num", "24260"],
        ]
    )
    candidates = extract_naic_number_candidates(representation)
    assert len(candidates) == 2
    validations = tuple(validate_naic_number_candidate(item) for item in candidates)
    resolution = resolve_naic_number_candidates(validations)
    assert resolution.reason_code == "single_normalized_value"
    assert resolution.selected is not None


def test_validation_reason_codes():
    empty = FieldCandidate(NAIC_NUMBER_FIELD, "", "test", ("page=1;word=0",))
    nullish = FieldCandidate(NAIC_NUMBER_FIELD, "N/A", "test", ("page=1;word=0",))
    short = FieldCandidate(NAIC_NUMBER_FIELD, "1234", "test", ("page=1;word=0",))
    long = FieldCandidate(NAIC_NUMBER_FIELD, "123456", "test", ("page=1;word=0",))
    bad = FieldCandidate(NAIC_NUMBER_FIELD, "abcde", "test", ("page=1;word=0",))
    good = FieldCandidate(NAIC_NUMBER_FIELD, "24260", "test", ("page=1;word=0",))
    assert validate_naic_number_candidate(empty).reason_code == "empty_value"
    assert validate_naic_number_candidate(nullish).reason_code == "empty_value"
    assert validate_naic_number_candidate(short).reason_code == "wrong_length"
    assert validate_naic_number_candidate(long).reason_code == "wrong_length"
    assert validate_naic_number_candidate(bad).reason_code == "invalid_characters"
    assert validate_naic_number_candidate(good).reason_code == "parseable_naic"


def test_reject_non_five_digit_after_label():
    for value, reason in (
        ("1234", "wrong_length"),
        ("123456", "wrong_length"),
        ("abcde", "invalid_characters"),
    ):
        representation = _representation_from_words([["NAIC", value]])
        candidates = extract_naic_number_candidates(representation)
        assert len(candidates) == 1
        validation = validate_naic_number_candidate(candidates[0])
        assert validation.valid is False
        assert validation.reason_code == reason
        resolution = resolve_naic_number_candidates((validation,))
        assert resolution.selected is None
        assert resolution.reason_code == "no_valid_candidates"


def test_shadow_success_allowlists_telemetry_and_match_exact():
    representation = _representation_from_words(
        [["NAIC", "Number", "24260"]],
        configuration_fingerprint=CONFIGURATION_FINGERPRINT,
    )
    emitted: list[tuple[str, dict]] = []

    outcome = shadow.observe_naic_number_shadow(
        b"safe-test-pdf",
        {"policy": {"naic_number": "24260"}},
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
    assert emitted[0][0] == "naic_number_shadow_observed"
    metadata = emitted[0][1]["metadata"]
    assert set(metadata) == _SUCCESS_METADATA_KEYS
    serialized = str(metadata)
    assert "24260" not in serialized
    assert "NAIC" not in serialized


def test_shadow_empty_candidates_comparison_modes():
    representation = _representation_from_words([["No", "label", "here"]])

    missing = shadow.observe_naic_number_shadow(
        b"safe-test-pdf",
        {"policy": {"naic_number": "24260"}},
        compare=True,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert missing.candidate_count == 0
    assert missing.resolution_status == "no_valid_candidates"
    assert missing.field_comparison == "candidate_missing"

    both = shadow.observe_naic_number_shadow(
        b"safe-test-pdf",
        {"policy": {}},
        compare=True,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert both.field_comparison == "both_missing"

    disabled = shadow.observe_naic_number_shadow(
        b"safe-test-pdf",
        {"policy": {"naic_number": "SHOULD-NOT-BE-READ"}},
        compare=False,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert disabled.field_comparison == "disabled"


def test_shadow_match_normalized_and_mismatch():
    representation = _representation_from_words([["NAIC", "Number", "24260"]])

    normalized = shadow.observe_naic_number_shadow(
        b"safe-test-pdf",
        {"policy": {"naic_number": " 24260 "}},
        compare=True,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert normalized.field_comparison == "match_normalized"

    mismatched = shadow.observe_naic_number_shadow(
        b"safe-test-pdf",
        {"policy": {"naic_number": "37923"}},
        compare=True,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert mismatched.field_comparison == "mismatch"


def test_shadow_idempotent_for_same_bytes():
    representation = _representation_from_words([["NAIC", "Number", "24260"]])
    process = lambda _source: representation
    first = shadow.observe_naic_number_shadow(
        b"same-bytes",
        {"policy": {"naic_number": "24260"}},
        compare=True,
        process=process,
        emit=lambda *_args, **_kwargs: None,
    )
    second = shadow.observe_naic_number_shadow(
        b"same-bytes",
        {"policy": {"naic_number": "24260"}},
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
    outcome = shadow.observe_naic_number_shadow(
        b"document text and naic 24260",
        {"policy": {"naic_number": "24260"}},
        compare=True,
        process=lambda _source: (_ for _ in ()).throw(
            RuntimeError("naic 24260 must not be logged")
        ),
        emit=lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("log down")),
    )
    assert outcome.status == "failure"
    assert outcome.failure_code == shadow.NAIC_NUMBER_SHADOW_FAILED

    emitted: list[dict] = []
    outcome = shadow.observe_naic_number_shadow(
        b"document text and naic 24260",
        {"policy": {"naic_number": "24260"}},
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
                "failure_code": "naic_number_shadow_failed",
                "provider_call_count": 0,
                "retry_count": 0,
                "token_count": 0,
                "estimated_cost_usd": 0.0,
            },
        }
    ]
    assert "24260" not in str(emitted)


def test_shadow_takes_no_session_and_no_orm():
    params = inspect.signature(shadow.observe_naic_number_shadow).parameters
    assert "session" not in params
    source = inspect.getsource(shadow.observe_naic_number_shadow)
    assert "session" not in source
    assert "query(" not in source
    assert "commit(" not in source


def test_modules_extraction_has_no_utils_or_application_import():
    import modules.extraction.naic_number_candidates as module

    source = inspect.getsource(module)
    assert "utils.naic_utils" not in source
    assert "from utils" not in source
    assert "import utils" not in source
    assert "core.application" not in source
    # Registry resolver must not be called; local name is resolve_naic_number_candidates.
    assert "resolve_naic_number(" not in source
    assert re.search(r"\bresolve_naic_number\b(?!_candidates)", source) is None


def test_extraction_service_disabled_never_calls_naic_number_shadow(monkeypatch):
    import core.extraction_service as extraction_service

    result = ({"policy": {"naic_number": "24260"}}, {"usage": 1}, None)
    naic_calls: list[object] = []
    monkeypatch.setattr(extraction_service, "process_pdf", lambda *_a, **_k: result)
    service = ExtractionService(
        object(),
        naic_number_shadow_runner=lambda *args, **kwargs: naic_calls.append(
            (args, kwargs)
        ),
    )
    assert service.process_pdf(b"document", "key") is result
    assert naic_calls == []


def test_extraction_service_shadows_once_and_preserves_baseline_tuple(monkeypatch):
    import core.extraction_service as extraction_service

    result = ({"policy": {"naic_number": "24260"}}, {"usage": 1}, None)
    calls = {"baseline": 0, "naic": 0}
    monkeypatch.setattr(
        extraction_service,
        "process_pdf",
        lambda *_a, **_k: calls.__setitem__("baseline", calls["baseline"] + 1) or result,
    )
    service = ExtractionService(
        object(),
        candidate_generation_mode="shadow",
        shadow_field_comparison_mode="shadow",
        naic_number_shadow_runner=lambda *_a, **_k: calls.__setitem__(
            "naic", calls["naic"] + 1
        ),
    )
    assert service.process_pdf(b"document", "key") is result
    assert calls == {"baseline": 1, "naic": 1}


def test_extraction_service_skips_on_baseline_error_and_contains_shadow_raise(
    monkeypatch,
):
    import core.extraction_service as extraction_service

    error_result = (None, {"usage": 1}, "baseline failed")
    monkeypatch.setattr(extraction_service, "process_pdf", lambda *_a, **_k: error_result)
    no_shadow = ExtractionService(
        object(),
        candidate_generation_mode="shadow",
        naic_number_shadow_runner=lambda *_a, **_k: pytest.fail("shadowed"),
    )
    assert no_shadow.process_pdf(b"document", "key") is error_result

    success_result = ({"baseline": True}, {}, None)
    monkeypatch.setattr(
        extraction_service, "process_pdf", lambda *_a, **_k: success_result
    )
    failed_shadow = ExtractionService(
        object(),
        candidate_generation_mode="shadow",
        naic_number_shadow_runner=lambda *_a, **_k: (_ for _ in ()).throw(
            RuntimeError("shadow failed")
        ),
    )
    assert failed_shadow.process_pdf(b"document", "key") is success_result


def test_configuration_fingerprint_is_stable_sha256():
    assert re.fullmatch(r"[0-9a-f]{64}", CONFIGURATION_FINGERPRINT)
    assert CONFIGURATION_FINGERPRINT == hashlib.sha256(
        (
            "naic_number_label_extractor|1.0.0|"
            "labels=naic number|naic num|naic no|naic #|naic|"
            "normalize=strip-nullish-digit5|"
            "validate=exact-5-digits"
        ).encode("utf-8")
    ).hexdigest()


def test_source_document_input_still_validates_sha():
    seen: list[SourceDocumentInput] = []

    def process(source_input: SourceDocumentInput) -> DocumentRepresentation:
        seen.append(source_input)
        return _representation_from_words([["NAIC", "Number", "24260"]])

    shadow.observe_naic_number_shadow(
        b"safe-test-pdf",
        {"policy": {"naic_number": "24260"}},
        compare=False,
        process=process,
        emit=lambda *_a, **_k: None,
    )
    assert len(seen) == 1
    assert seen[0].source.sha256 == hashlib.sha256(b"safe-test-pdf").hexdigest()
