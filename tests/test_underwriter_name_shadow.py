from __future__ import annotations

import hashlib
import inspect
import re

import pytest

from core.application import underwriter_name_shadow as shadow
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
from modules.extraction.underwriter_name_candidates import (
    CONFIGURATION_FINGERPRINT,
    UNDERWRITER_NAME_FIELD,
    extract_underwriter_name_candidates,
    normalize_underwriter_name,
    resolve_underwriter_name,
    validate_underwriter_name_candidate,
)
from utils.naic_utils import _normalize_carrier_name as naic_normalize_carrier_name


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

_FIXTURE_UNDERWRITER_FRAGMENTS = (
    "United Financial Casualty Company",
    "United Financial",
    "united financial",
    "Progressive",
    "progressive",
    "Foo",
    "Bar",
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


def test_normalize_underwriter_name_aligns_with_canonical_field_value():
    fixtures = (
        "United Financial Casualty Company",
        "United   Financial",
        "progressive",
        "  United Financial Casualty Company  ",
        "O'Brien & Sons",
        "",
        "A",
    )
    for value in fixtures:
        assert normalize_underwriter_name(value) == canonical_field_value(
            "underwriter_name", value
        )


def test_normalize_underwriter_name_disagrees_with_naic_utils():
    # Intentionally different contract (D-M07I-5): casefold+whitespace vs
    # upper + COMPANY→CO abbreviation (same intentional divergence as M07g).
    value = "United Financial Casualty Company"
    assert normalize_underwriter_name(value) == "united financial casualty company"
    assert naic_normalize_carrier_name(value) == "UNITED FINANCIAL CASUALTY CO"
    assert normalize_underwriter_name(value) != naic_normalize_carrier_name(value)


def test_extract_validate_resolve_success_underwritten_by():
    representation = _representation_from_words(
        [
            [
                "Underwritten",
                "by:",
                "United",
                "Financial",
                "Casualty",
                "Company",
            ]
        ]
    )
    candidates = extract_underwriter_name_candidates(representation)
    assert len(candidates) == 1
    assert candidates[0].field_name == UNDERWRITER_NAME_FIELD
    assert candidates[0].value == "United Financial Casualty Company"
    _assert_evidence_resolves(representation, candidates[0])

    validations = tuple(
        validate_underwriter_name_candidate(item) for item in candidates
    )
    assert validations[0].valid is True
    assert validations[0].reason_code == "parseable_name"

    resolution = resolve_underwriter_name(validations)
    assert resolution.reason_code == "single_normalized_value"
    assert resolution.selected is not None
    assert resolution.selected.value == "United Financial Casualty Company"


def test_extract_validate_resolve_success_underwriter():
    representation = _representation_from_words(
        [["Underwriter", "United", "Financial", "Casualty", "Company"]]
    )
    candidates = extract_underwriter_name_candidates(representation)
    assert len(candidates) == 1
    assert candidates[0].value == "United Financial Casualty Company"


def test_extract_multi_token_with_legal_suffix():
    representation = _representation_from_words(
        [
            [
                "Underwriter:",
                "United",
                "Financial",
                "Casualty",
                "Company",
            ]
        ]
    )
    candidates = extract_underwriter_name_candidates(representation)
    assert len(candidates) == 1
    assert candidates[0].value == "United Financial Casualty Company"
    assert len(candidates[0].value.split()) <= 8


def test_extract_label_variants_and_compacted_forms():
    underwritten = _representation_from_words(
        [["Underwritten", "by", "United", "Financial"]]
    )
    assert (
        extract_underwriter_name_candidates(underwritten)[0].value
        == "United Financial"
    )

    underwriter = _representation_from_words(
        [["Underwriter", "United", "Financial"]]
    )
    assert (
        extract_underwriter_name_candidates(underwriter)[0].value == "United Financial"
    )

    compacted = _representation_from_words(
        [["Underwrittenby:", "United", "Financial"]]
    )
    assert extract_underwriter_name_candidates(compacted)[0].value == "United Financial"

    compacted_alt = _representation_from_words(
        [["Underwriter:", "United", "Financial"]]
    )
    assert (
        extract_underwriter_name_candidates(compacted_alt)[0].value
        == "United Financial"
    )


def test_carrier_labels_are_not_underwriter_labels():
    carrier = _representation_from_words([["Carrier:", "Progressive"]])
    assert extract_underwriter_name_candidates(carrier) == ()

    insurance_company = _representation_from_words(
        [["Insurance", "Company:", "Foo"]]
    )
    assert extract_underwriter_name_candidates(insurance_company) == ()

    insurer = _representation_from_words([["Insurer:", "Bar"]])
    assert extract_underwriter_name_candidates(insurer) == ()

    insurance_carrier = _representation_from_words(
        [["Insurance", "Carrier", "Progressive"]]
    )
    assert extract_underwriter_name_candidates(insurance_carrier) == ()

    carrier_name = _representation_from_words(
        [["Carrier", "Name", "Progressive"]]
    )
    assert extract_underwriter_name_candidates(carrier_name) == ()


def test_stop_at_carrier_and_naic():
    carrier_stop = _representation_from_words(
        [["Underwriter:", "United", "Financial", "Carrier", "Progressive"]]
    )
    candidates = extract_underwriter_name_candidates(carrier_stop)
    assert len(candidates) == 1
    assert candidates[0].value == "United Financial"

    naic_stop = _representation_from_words(
        [["Underwriter:", "Foo", "NAIC", "12345"]]
    )
    candidates = extract_underwriter_name_candidates(naic_stop)
    assert len(candidates) == 1
    assert candidates[0].value == "Foo"


def test_bare_company_is_not_a_label():
    bare = _representation_from_words([["Company:", "Foo", "Bar"]])
    assert extract_underwriter_name_candidates(bare) == ()


def test_logo_header_without_label_yields_no_candidates():
    representation = _representation_from_words(
        [["United", "Financial", "Casualty", "Company"]]
    )
    candidates = extract_underwriter_name_candidates(representation)
    assert candidates == ()
    resolution = resolve_underwriter_name(())
    assert resolution.reason_code == "no_valid_candidates"
    assert resolution.selected is None


def test_max_value_tokens_truncated_at_eight():
    words = ["Underwriter"] + [f"Token{i}" for i in range(1, 12)]
    representation = _representation_from_words([words])
    candidates = extract_underwriter_name_candidates(representation)
    assert len(candidates) == 1
    assert candidates[0].value == " ".join(f"Token{i}" for i in range(1, 9))
    assert len(candidates[0].value.split()) == 8


def test_conflicting_candidates_are_preserved():
    representation = _representation_from_words(
        [
            ["Underwriter", "United", "Financial"],
            ["Underwritten", "by", "Foo", "Bar", "Company"],
        ]
    )
    candidates = extract_underwriter_name_candidates(representation)
    assert len(candidates) == 2
    validations = tuple(
        validate_underwriter_name_candidate(item) for item in candidates
    )
    resolution = resolve_underwriter_name(validations)
    assert resolution.reason_code == "conflicting_candidates"
    assert resolution.selected is None
    assert sum(1 for item in validations if item.valid) == 2


def test_duplicate_normalized_values_dedupe_to_single_resolution():
    representation = _representation_from_words(
        [
            ["Underwriter", "United", "Financial"],
            ["Underwritten", "by", "UNITED", "FINANCIAL"],
        ]
    )
    candidates = extract_underwriter_name_candidates(representation)
    assert len(candidates) == 2
    validations = tuple(
        validate_underwriter_name_candidate(item) for item in candidates
    )
    resolution = resolve_underwriter_name(validations)
    assert resolution.reason_code == "single_normalized_value"
    assert resolution.selected is not None
    assert (
        normalize_underwriter_name(str(resolution.selected.value))
        == "united financial"
    )


def test_validation_reason_codes():
    ok = FieldCandidate(
        UNDERWRITER_NAME_FIELD,
        "United Financial",
        "test",
        ("page=1;word=0",),
    )
    empty = FieldCandidate(UNDERWRITER_NAME_FIELD, "   ", "test", ("page=1;word=0",))
    short = FieldCandidate(UNDERWRITER_NAME_FIELD, "A", "test", ("page=1;word=0",))
    long = FieldCandidate(
        UNDERWRITER_NAME_FIELD, "X" * 121, "test", ("page=1;word=0",)
    )
    bad = FieldCandidate(
        UNDERWRITER_NAME_FIELD, "Prog@essive", "test", ("page=1;word=0",)
    )
    assert validate_underwriter_name_candidate(ok).reason_code == "parseable_name"
    assert validate_underwriter_name_candidate(empty).reason_code == "empty_value"
    assert validate_underwriter_name_candidate(short).reason_code == "too_short"
    assert validate_underwriter_name_candidate(long).reason_code == "too_long"
    assert (
        validate_underwriter_name_candidate(bad).reason_code == "implausible_charset"
    )
    assert validate_underwriter_name_candidate(short).valid is False


def test_label_with_empty_value_yields_no_candidate():
    representation = _representation_from_words([["Underwriter", "Policy", "Number"]])
    assert extract_underwriter_name_candidates(representation) == ()


def test_shadow_success_allowlists_telemetry_and_match_exact():
    representation = _representation_from_words(
        [["Underwriter", "United", "Financial", "Casualty", "Company"]],
        configuration_fingerprint=CONFIGURATION_FINGERPRINT,
    )
    emitted: list[tuple[str, dict]] = []

    outcome = shadow.observe_underwriter_name_shadow(
        b"safe-test-pdf",
        {"policy": {"underwriter_name": "United Financial Casualty Company"}},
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
    assert emitted[0][0] == "underwriter_name_shadow_observed"
    metadata = emitted[0][1]["metadata"]
    assert set(metadata) == _SUCCESS_METADATA_KEYS
    serialized = str(metadata)
    for fragment in _FIXTURE_UNDERWRITER_FRAGMENTS:
        assert fragment not in serialized
    assert "Underwriter" not in serialized


def test_shadow_empty_candidates_comparison_modes():
    representation = _representation_from_words([["No", "label", "here"]])

    missing = shadow.observe_underwriter_name_shadow(
        b"safe-test-pdf",
        {"policy": {"underwriter_name": "United Financial Casualty Company"}},
        compare=True,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert missing.candidate_count == 0
    assert missing.resolution_status == "no_valid_candidates"
    assert missing.field_comparison == "candidate_missing"

    both = shadow.observe_underwriter_name_shadow(
        b"safe-test-pdf",
        {"policy": {}},
        compare=True,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert both.field_comparison == "both_missing"

    disabled = shadow.observe_underwriter_name_shadow(
        b"safe-test-pdf",
        {"policy": {"underwriter_name": "SHOULD-NOT-BE-READ"}},
        compare=False,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert disabled.field_comparison == "disabled"


def test_shadow_match_normalized_and_mismatch():
    representation = _representation_from_words(
        [["Underwriter", "United", "Financial"]]
    )

    normalized = shadow.observe_underwriter_name_shadow(
        b"safe-test-pdf",
        {"policy": {"underwriter_name": "united financial"}},
        compare=True,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert normalized.field_comparison == "match_normalized"

    mismatched = shadow.observe_underwriter_name_shadow(
        b"safe-test-pdf",
        {"policy": {"underwriter_name": "Progressive"}},
        compare=True,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert mismatched.field_comparison == "mismatch"


def test_shadow_idempotent_for_same_bytes():
    representation = _representation_from_words(
        [["Underwriter", "United", "Financial"]]
    )
    process = lambda _source: representation
    first = shadow.observe_underwriter_name_shadow(
        b"same-bytes",
        {"policy": {"underwriter_name": "United Financial"}},
        compare=True,
        process=process,
        emit=lambda *_args, **_kwargs: None,
    )
    second = shadow.observe_underwriter_name_shadow(
        b"same-bytes",
        {"policy": {"underwriter_name": "United Financial"}},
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


def test_same_underwriter_on_two_pages_dedupes_to_one_distinct_value():
    representation = _representation_from_words(
        [
            ["Underwriter", "United", "Financial"],
            ["Underwriter", "United", "Financial"],
        ]
    )
    outcome = shadow.observe_underwriter_name_shadow(
        b"safe-test-pdf",
        {"policy": {"underwriter_name": "United Financial"}},
        compare=True,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert outcome.candidate_count == 2
    assert outcome.distinct_normalized_count == 1
    assert outcome.resolution_status == "resolved"


def test_shadow_contains_processing_and_telemetry_failures():
    outcome = shadow.observe_underwriter_name_shadow(
        b"document text and underwriter United Financial",
        {"policy": {"underwriter_name": "United Financial"}},
        compare=True,
        process=lambda _source: (_ for _ in ()).throw(
            RuntimeError("United Financial must not be logged")
        ),
        emit=lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("log down")),
    )
    assert outcome.status == "failure"
    assert outcome.failure_code == shadow.UNDERWRITER_NAME_SHADOW_FAILED

    emitted: list[dict] = []
    outcome = shadow.observe_underwriter_name_shadow(
        b"document text and underwriter United Financial",
        {"policy": {"underwriter_name": "United Financial"}},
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
                "failure_code": "underwriter_name_shadow_failed",
                "provider_call_count": 0,
                "retry_count": 0,
                "token_count": 0,
                "estimated_cost_usd": 0.0,
            },
        }
    ]
    assert "United Financial" not in str(emitted)


def test_shadow_contains_malformed_pdf_bytes():
    outcome = shadow.observe_underwriter_name_shadow(
        b"not-a-real-pdf",
        {"policy": {"underwriter_name": "United Financial"}},
        compare=True,
        emit=lambda *_args, **_kwargs: None,
    )
    assert outcome.status == "failure"
    assert outcome.failure_code == shadow.UNDERWRITER_NAME_SHADOW_FAILED


def test_shadow_takes_no_session_and_no_orm():
    params = inspect.signature(shadow.observe_underwriter_name_shadow).parameters
    assert "session" not in params
    source = inspect.getsource(shadow.observe_underwriter_name_shadow)
    assert "session" not in source
    assert "query(" not in source
    assert "commit(" not in source


def test_extraction_service_disabled_never_calls_field_shadows(monkeypatch):
    import core.extraction_service as extraction_service

    result = (
        {"policy": {"underwriter_name": "United Financial"}},
        {"usage": 1},
        None,
    )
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
        carrier_name_shadow_runner=lambda *args, **kwargs: calls.append(
            ("carrier", args, kwargs)
        ),
        underwriter_name_shadow_runner=lambda *args, **kwargs: calls.append(
            ("underwriter", args, kwargs)
        ),
    )
    assert service.process_pdf(b"document", "key") is result
    assert calls == []


def test_extraction_service_underwriter_shadow_failure_preserves_baseline(monkeypatch):
    import core.extraction_service as extraction_service

    success_result = ({"baseline": True}, {}, None)
    monkeypatch.setattr(
        extraction_service, "process_pdf", lambda *_a, **_k: success_result
    )
    other_calls = {
        "policy": 0,
        "effective": 0,
        "expiration": 0,
        "insured": 0,
        "carrier": 0,
    }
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
        insured_name_shadow_runner=lambda *_a, **_k: other_calls.__setitem__(
            "insured", other_calls["insured"] + 1
        ),
        carrier_name_shadow_runner=lambda *_a, **_k: other_calls.__setitem__(
            "carrier", other_calls["carrier"] + 1
        ),
        underwriter_name_shadow_runner=lambda *_a, **_k: (_ for _ in ()).throw(
            RuntimeError("underwriter-name shadow failed")
        ),
    )
    assert service.process_pdf(b"document", "key") is success_result
    assert other_calls == {
        "policy": 1,
        "effective": 1,
        "expiration": 1,
        "insured": 1,
        "carrier": 1,
    }


def test_extraction_service_baseline_error_skips_underwriter_shadow(monkeypatch):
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
        carrier_name_shadow_runner=lambda *_a, **_k: pytest.fail("carrier shadowed"),
        underwriter_name_shadow_runner=lambda *_a, **_k: pytest.fail(
            "underwriter shadowed"
        ),
    )
    assert service.process_pdf(b"document", "key") is error_result


def test_extraction_service_passes_comparison_mode_to_underwriter_runner(monkeypatch):
    import core.extraction_service as extraction_service

    result = (
        {"policy": {"underwriter_name": "United Financial"}},
        {},
        None,
    )
    monkeypatch.setattr(extraction_service, "process_pdf", lambda *_a, **_k: result)
    seen: list[tuple[tuple, dict]] = []
    service = ExtractionService(
        object(),
        candidate_generation_mode="shadow",
        shadow_field_comparison_mode="shadow",
        policy_number_shadow_runner=lambda *_a, **_k: None,
        effective_date_shadow_runner=lambda *_a, **_k: None,
        expiration_date_shadow_runner=lambda *_a, **_k: None,
        insured_name_shadow_runner=lambda *_a, **_k: None,
        carrier_name_shadow_runner=lambda *_a, **_k: None,
        underwriter_name_shadow_runner=lambda *args, **kwargs: seen.append(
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
            "underwriter_name_label_extractor|1.0.0|"
            "labels=underwritten by|underwriter|"
            "underwrittenby|underwriter|"
            "max_value_tokens=8|"
            "stop=carrier|insurer|underwriter|underwritten|naic|policy|effective|"
            "expiration|exp|insured|named|form|vin|premium|address|city|state|zip|"
            "street|mailing|mail|dba|trading|vehicle|garaging|coverage|limit|"
            "deductible|producer|agency|agent|broker|"
            "normalize=whitespace-collapse+strip+casefold|"
            "validate_len=2-120"
        ).encode("utf-8")
    ).hexdigest()


def test_modules_extraction_has_no_application_import():
    import modules.extraction.underwriter_name_candidates as module

    source = inspect.getsource(module)
    assert "core.application" not in source
    assert "extraction_corrections" not in source
    assert "import utils" not in source
    assert "from utils" not in source
    assert "import modules.extraction.document_routing" not in source
    assert "from modules.extraction.document_routing" not in source


def test_source_document_input_still_validates_sha():
    seen: list[SourceDocumentInput] = []

    def process(source_input: SourceDocumentInput) -> DocumentRepresentation:
        seen.append(source_input)
        return _representation_from_words(
            [["Underwriter", "United", "Financial"]]
        )

    shadow.observe_underwriter_name_shadow(
        b"safe-test-pdf",
        {"policy": {"underwriter_name": "United Financial"}},
        compare=False,
        process=process,
        emit=lambda *_a, **_k: None,
    )
    assert len(seen) == 1
    assert seen[0].source.sha256 == hashlib.sha256(b"safe-test-pdf").hexdigest()
