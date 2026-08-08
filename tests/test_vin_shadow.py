from __future__ import annotations

import hashlib
import inspect
import re

import pytest

from core.application import vin_shadow as shadow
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
from modules.extraction.vin_candidates import (
    CONFIGURATION_FINGERPRINT,
    VIN_FIELD,
    extract_vin_candidates,
    normalize_vin_candidate,
    resolve_vin_candidates,
    validate_vin_candidate,
)
from utils.vehicle_utils import normalize_vin


_FIXTURE_VIN = "1FTBW2CM5HKA12345"
_FIXTURE_VIN_B = "JH4KA8260MC000000"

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
        (_FIXTURE_VIN, _FIXTURE_VIN),
        (f" {_FIXTURE_VIN.lower()} ", _FIXTURE_VIN),
        ("1FTBW2CM5HKA1234", None),  # 16 chars
        ("1FTBW2CM5HKA123456", None),  # 18 chars
        ("1FTBW2CM5HKA1234I", None),  # I invalid
        ("1FTBW2CM5HKA1234O", None),  # O invalid
        ("1FTBW2CM5HKA1234Q", None),  # Q invalid
        ("1FTBW2CM5-HKA1234", None),  # hyphen
        ("null", None),
        ("", None),
        (None, None),
        ("N/A", None),
        ("-", None),
    ],
)
def test_normalize_vin_candidate_aligns_with_utils(value, expected_utils):
    utils_result = normalize_vin(value)
    shadow_result = normalize_vin_candidate(value if value is not None else "")
    if expected_utils is None:
        assert utils_result is None
        assert shadow_result == ""
    else:
        assert utils_result == expected_utils
        assert shadow_result == expected_utils


def test_extract_validate_resolve_success_path():
    representation = _representation_from_words(
        [["VIN", _FIXTURE_VIN, "Named", "Insured"]]
    )
    candidates = extract_vin_candidates(representation)
    assert len(candidates) >= 1
    assert candidates[0].field_name == VIN_FIELD
    assert candidates[0].value == _FIXTURE_VIN
    _assert_evidence_resolves(representation, candidates[0])

    validations = tuple(validate_vin_candidate(item) for item in candidates)
    assert validations[0].valid is True
    assert validations[0].reason_code == "parseable_vin"

    resolution = resolve_vin_candidates(validations)
    assert resolution.reason_code == "single_normalized_value"
    assert resolution.selected is not None
    assert resolution.selected.value == _FIXTURE_VIN


@pytest.mark.parametrize(
    "words",
    [
        ["VIN", _FIXTURE_VIN],
        ["V.I.N.", _FIXTURE_VIN],
        ["Vehicle", "Identification", _FIXTURE_VIN],
        ["Vehicle", "Identification", "Number", _FIXTURE_VIN],
    ],
)
def test_approved_label_phrases_extract_adjacent_token(words):
    representation = _representation_from_words([words])
    candidates = extract_vin_candidates(representation)
    assert len(candidates) == 1
    assert candidates[0].value == _FIXTURE_VIN
    assert candidates[0].field_name == VIN_FIELD


@pytest.mark.parametrize(
    "words",
    [
        ["VIN#", _FIXTURE_VIN],
        ["vin", _FIXTURE_VIN],
        ["vehicleidentification", _FIXTURE_VIN],
        ["vehicleidentificationnumber", _FIXTURE_VIN],
        ["v.i.n.", _FIXTURE_VIN],
    ],
)
def test_compacted_labels_extract(words):
    representation = _representation_from_words([words])
    candidates = extract_vin_candidates(representation)
    assert len(candidates) == 1
    assert candidates[0].value == _FIXTURE_VIN


def test_extract_empty_when_no_label():
    representation = _representation_from_words([["Named", "Insured", "Acme", "Corp"]])
    candidates = extract_vin_candidates(representation)
    assert candidates == ()
    resolution = resolve_vin_candidates(())
    assert resolution.reason_code == "no_valid_candidates"
    assert resolution.selected is None


def test_bare_vin_unlabeled_yield_zero_candidates():
    representation = _representation_from_words([[_FIXTURE_VIN, "extra", "text"]])
    candidates = extract_vin_candidates(representation)
    assert candidates == ()


def test_serial_number_and_unit_labels_are_not_vin_labels():
    representation = _representation_from_words(
        [
            ["Serial", "Number", _FIXTURE_VIN],
            ["Unit", "#", _FIXTURE_VIN],
            ["Policy", "Number", _FIXTURE_VIN],
        ]
    )
    candidates = extract_vin_candidates(representation)
    assert candidates == ()


def test_multiple_distinct_vins_resolve_as_multiple_expected():
    representation = _representation_from_words(
        [
            ["VIN", _FIXTURE_VIN],
            ["VIN", _FIXTURE_VIN_B],
        ]
    )
    candidates = extract_vin_candidates(representation)
    assert len(candidates) == 2
    validations = tuple(validate_vin_candidate(item) for item in candidates)
    resolution = resolve_vin_candidates(validations)
    assert resolution.reason_code == "resolution.multiple_expected"
    assert resolution.selected is None
    assert sum(1 for item in validations if item.valid) == 2
    assert shadow._resolution_status(resolution) == "multiple_expected"

    emitted: list[tuple[str, dict]] = []
    outcome = shadow.observe_vin_shadow(
        b"safe-test-pdf",
        {"vehicles": [{"vin": _FIXTURE_VIN}]},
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
            ["VIN", _FIXTURE_VIN],
            ["Vehicle", "Identification", "Number", _FIXTURE_VIN.lower()],
        ]
    )
    candidates = extract_vin_candidates(representation)
    assert len(candidates) == 2
    validations = tuple(validate_vin_candidate(item) for item in candidates)
    resolution = resolve_vin_candidates(validations)
    assert resolution.reason_code == "single_normalized_value"
    assert resolution.selected is not None


def test_validation_reason_codes():
    empty = FieldCandidate(VIN_FIELD, "", "test", ("page=1;word=0",))
    nullish = FieldCandidate(VIN_FIELD, "N/A", "test", ("page=1;word=0",))
    short = FieldCandidate(VIN_FIELD, "1FTBW2CM5HKA1234", "test", ("page=1;word=0",))
    long = FieldCandidate(VIN_FIELD, "1FTBW2CM5HKA123456", "test", ("page=1;word=0",))
    bad_ioq = FieldCandidate(VIN_FIELD, "1FTBW2CM5HKA1234I", "test", ("page=1;word=0",))
    hyphen = FieldCandidate(VIN_FIELD, "1FTBW2CM5-HKA1234", "test", ("page=1;word=0",))
    good = FieldCandidate(VIN_FIELD, _FIXTURE_VIN, "test", ("page=1;word=0",))
    assert validate_vin_candidate(empty).reason_code == "empty_value"
    assert validate_vin_candidate(nullish).reason_code == "empty_value"
    assert validate_vin_candidate(short).reason_code == "wrong_length"
    assert validate_vin_candidate(long).reason_code == "wrong_length"
    assert validate_vin_candidate(bad_ioq).reason_code == "invalid_characters"
    assert validate_vin_candidate(hyphen).reason_code == "invalid_characters"
    assert validate_vin_candidate(good).reason_code == "parseable_vin"


def test_reject_invalid_after_label():
    for value, reason in (
        ("1FTBW2CM5HKA1234", "wrong_length"),
        ("1FTBW2CM5HKA123456", "wrong_length"),
        ("1FTBW2CM5HKA1234I", "invalid_characters"),
        ("1FTBW2CM5-HKA1234", "invalid_characters"),
    ):
        representation = _representation_from_words([["VIN", value]])
        candidates = extract_vin_candidates(representation)
        assert len(candidates) == 1
        validation = validate_vin_candidate(candidates[0])
        assert validation.valid is False
        assert validation.reason_code == reason
        resolution = resolve_vin_candidates((validation,))
        assert resolution.selected is None
        assert resolution.reason_code == "no_valid_candidates"


def test_shadow_success_allowlists_telemetry_and_match_exact():
    representation = _representation_from_words(
        [["VIN", _FIXTURE_VIN]],
        configuration_fingerprint=CONFIGURATION_FINGERPRINT,
    )
    emitted: list[tuple[str, dict]] = []

    outcome = shadow.observe_vin_shadow(
        b"safe-test-pdf",
        {"vehicles": [{"vin": _FIXTURE_VIN}]},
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
    assert emitted[0][0] == "vin_shadow_observed"
    metadata = emitted[0][1]["metadata"]
    assert set(metadata) == _SUCCESS_METADATA_KEYS
    serialized = str(metadata)
    assert _FIXTURE_VIN not in serialized
    assert "VIN" not in serialized


def test_shadow_empty_candidates_comparison_modes():
    representation = _representation_from_words([["No", "label", "here"]])

    missing = shadow.observe_vin_shadow(
        b"safe-test-pdf",
        {"vehicles": [{"vin": _FIXTURE_VIN}]},
        compare=True,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert missing.candidate_count == 0
    assert missing.resolution_status == "no_valid_candidates"
    assert missing.field_comparison == "candidate_missing"

    both = shadow.observe_vin_shadow(
        b"safe-test-pdf",
        {"vehicles": []},
        compare=True,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert both.field_comparison == "both_missing"

    disabled = shadow.observe_vin_shadow(
        b"safe-test-pdf",
        {"vehicles": [{"vin": "SHOULD-NOT-BE-READ"}]},
        compare=False,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert disabled.field_comparison == "disabled"


def test_shadow_match_normalized_and_mismatch():
    representation = _representation_from_words([["VIN", _FIXTURE_VIN]])

    normalized = shadow.observe_vin_shadow(
        b"safe-test-pdf",
        {"vehicles": [{"vin": f" {_FIXTURE_VIN.lower()} "}]},
        compare=True,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert normalized.field_comparison == "match_normalized"

    mismatched = shadow.observe_vin_shadow(
        b"safe-test-pdf",
        {"vehicles": [{"vin": _FIXTURE_VIN_B}]},
        compare=True,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert mismatched.field_comparison == "mismatch"


def test_baseline_uses_first_non_empty_vehicle_vin_only():
    representation = _representation_from_words([["VIN", _FIXTURE_VIN]])

    first_wins = shadow.observe_vin_shadow(
        b"safe-test-pdf",
        {
            "vehicles": [
                {"vin": ""},
                {"vin": _FIXTURE_VIN},
                {"vin": _FIXTURE_VIN_B},
            ]
        },
        compare=True,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert first_wins.field_comparison == "match_exact"

    mismatch_vs_first = shadow.observe_vin_shadow(
        b"safe-test-pdf",
        {
            "vehicles": [
                {"vin": _FIXTURE_VIN_B},
                {"vin": _FIXTURE_VIN},
            ]
        },
        compare=True,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert mismatch_vs_first.field_comparison == "mismatch"


def test_baseline_does_not_read_coverage_vehicle_vin():
    representation = _representation_from_words([["VIN", _FIXTURE_VIN]])
    outcome = shadow.observe_vin_shadow(
        b"safe-test-pdf",
        {
            "vehicles": [],
            "coverages": [{"vehicle_vin": _FIXTURE_VIN}],
        },
        compare=True,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert outcome.field_comparison == "baseline_missing"


def test_empty_vehicles_baseline_missing_when_candidate_present():
    representation = _representation_from_words([["VIN", _FIXTURE_VIN]])
    outcome = shadow.observe_vin_shadow(
        b"safe-test-pdf",
        {"vehicles": []},
        compare=True,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert outcome.field_comparison == "baseline_missing"


def test_shadow_idempotent_for_same_bytes():
    representation = _representation_from_words([["VIN", _FIXTURE_VIN]])
    process = lambda _source: representation
    first = shadow.observe_vin_shadow(
        b"same-bytes",
        {"vehicles": [{"vin": _FIXTURE_VIN}]},
        compare=True,
        process=process,
        emit=lambda *_args, **_kwargs: None,
    )
    second = shadow.observe_vin_shadow(
        b"same-bytes",
        {"vehicles": [{"vin": _FIXTURE_VIN}]},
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
    outcome = shadow.observe_vin_shadow(
        b"document text and vin 1FTBW2CM5HKA12345",
        {"vehicles": [{"vin": _FIXTURE_VIN}]},
        compare=True,
        process=lambda _source: (_ for _ in ()).throw(
            RuntimeError("vin 1FTBW2CM5HKA12345 must not be logged")
        ),
        emit=lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("log down")),
    )
    assert outcome.status == "failure"
    assert outcome.failure_code == shadow.VIN_SHADOW_FAILED

    emitted: list[dict] = []
    outcome = shadow.observe_vin_shadow(
        b"document text and vin 1FTBW2CM5HKA12345",
        {"vehicles": [{"vin": _FIXTURE_VIN}]},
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
                "failure_code": "vin_shadow_failed",
                "provider_call_count": 0,
                "retry_count": 0,
                "token_count": 0,
                "estimated_cost_usd": 0.0,
            },
        }
    ]
    assert _FIXTURE_VIN not in str(emitted)


def test_shadow_takes_no_session_and_no_orm():
    params = inspect.signature(shadow.observe_vin_shadow).parameters
    assert "session" not in params
    source = inspect.getsource(shadow.observe_vin_shadow)
    assert "session" not in source
    assert "query(" not in source
    assert "commit(" not in source


def test_modules_extraction_has_no_utils_or_application_import():
    import modules.extraction.vin_candidates as module

    source = inspect.getsource(module)
    assert "utils.vehicle_utils" not in source
    assert "from utils" not in source
    assert "import utils" not in source
    assert "core.application" not in source


def test_extraction_service_disabled_never_calls_vin_shadow(monkeypatch):
    import core.extraction_service as extraction_service

    result = ({"vehicles": [{"vin": _FIXTURE_VIN}]}, {"usage": 1}, None)
    vin_calls: list[object] = []
    monkeypatch.setattr(extraction_service, "process_pdf", lambda *_a, **_k: result)
    service = ExtractionService(
        object(),
        vin_shadow_runner=lambda *args, **kwargs: vin_calls.append((args, kwargs)),
    )
    assert service.process_pdf(b"document", "key") is result
    assert vin_calls == []


def test_extraction_service_shadows_once_and_preserves_baseline_tuple(monkeypatch):
    import core.extraction_service as extraction_service

    result = ({"vehicles": [{"vin": _FIXTURE_VIN}]}, {"usage": 1}, None)
    calls = {"baseline": 0, "vin": 0}
    monkeypatch.setattr(
        extraction_service,
        "process_pdf",
        lambda *_a, **_k: calls.__setitem__("baseline", calls["baseline"] + 1) or result,
    )
    service = ExtractionService(
        object(),
        candidate_generation_mode="shadow",
        shadow_field_comparison_mode="shadow",
        vin_shadow_runner=lambda *_a, **_k: calls.__setitem__("vin", calls["vin"] + 1),
    )
    assert service.process_pdf(b"document", "key") is result
    assert calls == {"baseline": 1, "vin": 1}


def test_extraction_service_skips_on_baseline_error_and_contains_shadow_raise(
    monkeypatch,
):
    import core.extraction_service as extraction_service

    error_result = (None, {"usage": 1}, "baseline failed")
    monkeypatch.setattr(extraction_service, "process_pdf", lambda *_a, **_k: error_result)
    no_shadow = ExtractionService(
        object(),
        candidate_generation_mode="shadow",
        vin_shadow_runner=lambda *_a, **_k: pytest.fail("shadowed"),
    )
    assert no_shadow.process_pdf(b"document", "key") is error_result

    success_result = ({"baseline": True}, {}, None)
    monkeypatch.setattr(
        extraction_service, "process_pdf", lambda *_a, **_k: success_result
    )
    failed_shadow = ExtractionService(
        object(),
        candidate_generation_mode="shadow",
        vin_shadow_runner=lambda *_a, **_k: (_ for _ in ()).throw(
            RuntimeError("shadow failed")
        ),
    )
    assert failed_shadow.process_pdf(b"document", "key") is success_result


def test_configuration_fingerprint_is_stable_sha256():
    assert re.fullmatch(r"[0-9a-f]{64}", CONFIGURATION_FINGERPRINT)
    assert CONFIGURATION_FINGERPRINT == hashlib.sha256(
        (
            "vin_label_extractor|1.0.0|"
            "labels=vehicle identification number|vehicle identification|v.i.n.|vin|"
            "compacted=vehicleidentificationnumber|vehicleidentification|vin|vin#|v.i.n.|"
            "normalize=strip-upper-nullish-vin17|"
            "validate=exact-17-vin-charset-no-checkdigit|"
            "identity=entity_type=vehicle|entity_key=normalized_vin|ordinal=1-based-emission-order"
        ).encode("utf-8")
    ).hexdigest()


def test_source_document_input_still_validates_sha():
    seen: list[SourceDocumentInput] = []

    def process(source_input: SourceDocumentInput) -> DocumentRepresentation:
        seen.append(source_input)
        return _representation_from_words([["VIN", _FIXTURE_VIN]])

    shadow.observe_vin_shadow(
        b"safe-test-pdf",
        {"vehicles": [{"vin": _FIXTURE_VIN}]},
        compare=False,
        process=process,
        emit=lambda *_a, **_k: None,
    )
    assert len(seen) == 1
    assert seen[0].source.sha256 == hashlib.sha256(b"safe-test-pdf").hexdigest()
