from __future__ import annotations

import hashlib
import inspect
import re
from types import SimpleNamespace

import pytest

from core.application import effective_date_shadow as shadow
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
from modules.extraction.effective_date_candidates import (
    CONFIGURATION_FINGERPRINT,
    EFFECTIVE_DATE_FIELD,
    extract_effective_date_candidates,
    normalize_effective_date,
    resolve_effective_date,
    validate_effective_date_candidate,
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


def test_normalize_effective_date_aligns_with_canonical_field_value():
    fixtures = (
        "2024-01-15",
        "01/15/2024",
        "not-a-date",
        "  2024-01-15  ",
        "13/45/2024",
        "",
    )
    for value in fixtures:
        assert normalize_effective_date(value) == canonical_field_value(
            "effective_date", value
        )


def test_extract_validate_resolve_success_path():
    representation = _representation_from_words(
        [["Effective", "Date:", "01/15/2024", "Named", "Insured"]]
    )
    candidates = extract_effective_date_candidates(representation)
    assert len(candidates) >= 1
    assert candidates[0].field_name == EFFECTIVE_DATE_FIELD
    assert candidates[0].value == "01/15/2024"
    _assert_evidence_resolves(representation, candidates[0])

    validations = tuple(validate_effective_date_candidate(item) for item in candidates)
    assert validations[0].valid is True
    assert validations[0].reason_code == "parseable_date"

    resolution = resolve_effective_date(validations)
    assert resolution.reason_code == "single_normalized_value"
    assert resolution.selected is not None
    assert resolution.selected.value == "01/15/2024"


def test_extract_eff_date_and_policy_effective_date_labels():
    eff = _representation_from_words([["Eff", "Date", "2024-01-15"]])
    candidates = extract_effective_date_candidates(eff)
    assert len(candidates) == 1
    assert candidates[0].value == "2024-01-15"

    policy_prefix = _representation_from_words(
        [["Policy", "Effective", "Date", "01/15/2024"]]
    )
    candidates = extract_effective_date_candidates(policy_prefix)
    assert len(candidates) == 1
    assert candidates[0].value == "01/15/2024"

    bare = _representation_from_words([["Effective", "01/15/2024"]])
    assert extract_effective_date_candidates(bare) == ()


def test_extract_empty_when_no_label():
    representation = _representation_from_words([["Named", "Insured", "Acme", "Corp"]])
    candidates = extract_effective_date_candidates(representation)
    assert candidates == ()
    resolution = resolve_effective_date(())
    assert resolution.reason_code == "no_valid_candidates"
    assert resolution.selected is None


def test_extract_skips_non_date_and_unparseable_tokens():
    non_date = _representation_from_words([["Effective", "Date", "TBD"]])
    assert extract_effective_date_candidates(non_date) == ()

    bad = _representation_from_words([["Effective", "Date", "13/45/2024"]])
    assert extract_effective_date_candidates(bad) == ()


def test_conflicting_candidates_are_preserved():
    representation = _representation_from_words(
        [
            ["Effective", "Date", "01/15/2024"],
            ["Eff", "Date", "02/01/2024"],
        ]
    )
    candidates = extract_effective_date_candidates(representation)
    assert len(candidates) == 2
    validations = tuple(validate_effective_date_candidate(item) for item in candidates)
    resolution = resolve_effective_date(validations)
    assert resolution.reason_code == "conflicting_candidates"
    assert resolution.selected is None
    assert sum(1 for item in validations if item.valid) == 2


def test_duplicate_normalized_values_dedupe_to_single_resolution():
    representation = _representation_from_words(
        [
            ["Effective", "Date", "01/15/2024"],
            ["Eff", "Date", "2024-01-15"],
        ]
    )
    candidates = extract_effective_date_candidates(representation)
    assert len(candidates) == 2
    validations = tuple(validate_effective_date_candidate(item) for item in candidates)
    resolution = resolve_effective_date(validations)
    assert resolution.reason_code == "single_normalized_value"
    assert resolution.selected is not None
    assert normalize_effective_date(str(resolution.selected.value)) == "2024-01-15"


def test_validation_reason_codes():
    ok = FieldCandidate(EFFECTIVE_DATE_FIELD, "01/15/2024", "test", ("page=1;word=0",))
    bad = FieldCandidate(EFFECTIVE_DATE_FIELD, "not-a-date", "test", ("page=1;word=0",))
    old = FieldCandidate(EFFECTIVE_DATE_FIELD, "1889-01-01", "test", ("page=1;word=0",))
    assert validate_effective_date_candidate(ok).reason_code == "parseable_date"
    assert validate_effective_date_candidate(bad).reason_code == "unparseable_date"
    assert validate_effective_date_candidate(old).reason_code == "implausible_year"
    assert validate_effective_date_candidate(old).valid is False


def test_shadow_success_allowlists_telemetry_and_match_exact():
    representation = _representation_from_words(
        [["Effective", "Date", "01/15/2024"]],
        configuration_fingerprint=CONFIGURATION_FINGERPRINT,
    )
    emitted: list[tuple[str, dict]] = []

    outcome = shadow.observe_effective_date_shadow(
        b"safe-test-pdf",
        {"policy": {"effective_date": "01/15/2024"}},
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
    assert emitted[0][0] == "effective_date_shadow_observed"
    metadata = emitted[0][1]["metadata"]
    assert set(metadata) == _SUCCESS_METADATA_KEYS
    serialized = str(metadata)
    assert "01/15/2024" not in serialized
    assert "2024-01-15" not in serialized
    assert "Effective" not in serialized


def test_shadow_empty_candidates_comparison_modes():
    representation = _representation_from_words([["No", "label", "here"]])

    missing = shadow.observe_effective_date_shadow(
        b"safe-test-pdf",
        {"policy": {"effective_date": "2024-01-15"}},
        compare=True,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert missing.candidate_count == 0
    assert missing.resolution_status == "no_valid_candidates"
    assert missing.field_comparison == "candidate_missing"

    both = shadow.observe_effective_date_shadow(
        b"safe-test-pdf",
        {"policy": {}},
        compare=True,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert both.field_comparison == "both_missing"

    disabled = shadow.observe_effective_date_shadow(
        b"safe-test-pdf",
        {"policy": {"effective_date": "SHOULD-NOT-BE-READ"}},
        compare=False,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert disabled.field_comparison == "disabled"


def test_shadow_match_normalized_and_mismatch():
    representation = _representation_from_words([["Effective", "Date", "01/15/2024"]])

    normalized = shadow.observe_effective_date_shadow(
        b"safe-test-pdf",
        {"policy": {"effective_date": "2024-01-15"}},
        compare=True,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert normalized.field_comparison == "match_normalized"

    mismatched = shadow.observe_effective_date_shadow(
        b"safe-test-pdf",
        {"policy": {"effective_date": "2025-12-31"}},
        compare=True,
        process=lambda _source: representation,
        emit=lambda *_args, **_kwargs: None,
    )
    assert mismatched.field_comparison == "mismatch"


def test_shadow_idempotent_for_same_bytes():
    representation = _representation_from_words([["Effective", "Date", "01/15/2024"]])
    process = lambda _source: representation
    first = shadow.observe_effective_date_shadow(
        b"same-bytes",
        {"policy": {"effective_date": "01/15/2024"}},
        compare=True,
        process=process,
        emit=lambda *_args, **_kwargs: None,
    )
    second = shadow.observe_effective_date_shadow(
        b"same-bytes",
        {"policy": {"effective_date": "01/15/2024"}},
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
    outcome = shadow.observe_effective_date_shadow(
        b"document text and date 01/15/2024",
        {"policy": {"effective_date": "01/15/2024"}},
        compare=True,
        process=lambda _source: (_ for _ in ()).throw(
            RuntimeError("01/15/2024 must not be logged")
        ),
        emit=lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("log down")),
    )
    assert outcome.status == "failure"
    assert outcome.failure_code == shadow.EFFECTIVE_DATE_SHADOW_FAILED

    emitted: list[dict] = []
    outcome = shadow.observe_effective_date_shadow(
        b"document text and date 01/15/2024",
        {"policy": {"effective_date": "01/15/2024"}},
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
                "failure_code": "effective_date_shadow_failed",
                "provider_call_count": 0,
                "retry_count": 0,
                "token_count": 0,
                "estimated_cost_usd": 0.0,
            },
        }
    ]
    assert "01/15/2024" not in str(emitted)


def test_shadow_takes_no_session_and_no_orm():
    params = inspect.signature(shadow.observe_effective_date_shadow).parameters
    assert "session" not in params
    source = inspect.getsource(shadow.observe_effective_date_shadow)
    assert "session" not in source
    assert "query(" not in source
    assert "commit(" not in source


def test_extraction_service_disabled_never_calls_field_shadows(monkeypatch):
    import core.extraction_service as extraction_service

    result = ({"policy": {"effective_date": "2024-01-15"}}, {"usage": 1}, None)
    policy_calls: list[object] = []
    date_calls: list[object] = []
    monkeypatch.setattr(extraction_service, "process_pdf", lambda *_a, **_k: result)
    service = ExtractionService(
        object(),
        policy_number_shadow_runner=lambda *args, **kwargs: policy_calls.append(
            (args, kwargs)
        ),
        effective_date_shadow_runner=lambda *args, **kwargs: date_calls.append(
            (args, kwargs)
        ),
    )
    assert service.process_pdf(b"document", "key") is result
    assert policy_calls == []
    assert date_calls == []


def test_extraction_service_shadows_all_nine_once_and_preserves_baseline_tuple(
    monkeypatch,
):
    import core.extraction_service as extraction_service

    result = (
        {
            "policy": {
                "policy_number": "ABC",
                "effective_date": "2024-01-15",
                "expiration_date": "2025-01-15",
                "insured_name": "John Smith",
                "carrier_name": "Progressive",
                "underwriter_name": "United Financial Casualty Company",
                "naic_number": "24260",
            },
            "endorsement": {"endorsement_form_number": "CA 20 01"},
            "vehicles": [{"vin": "1FTBW2CM5HKA12345"}],
        },
        {"usage": 1},
        None,
    )
    calls = {
        "baseline": 0,
        "policy": 0,
        "effective": 0,
        "expiration": 0,
        "insured": 0,
        "carrier": 0,
        "underwriter": 0,
        "naic": 0,
        "form": 0,
        "vin": 0,
    }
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
        effective_date_shadow_runner=lambda *_a, **_k: calls.__setitem__(
            "effective", calls["effective"] + 1
        ),
        expiration_date_shadow_runner=lambda *_a, **_k: calls.__setitem__(
            "expiration", calls["expiration"] + 1
        ),
        insured_name_shadow_runner=lambda *_a, **_k: calls.__setitem__(
            "insured", calls["insured"] + 1
        ),
        carrier_name_shadow_runner=lambda *_a, **_k: calls.__setitem__(
            "carrier", calls["carrier"] + 1
        ),
        underwriter_name_shadow_runner=lambda *_a, **_k: calls.__setitem__(
            "underwriter", calls["underwriter"] + 1
        ),
        naic_number_shadow_runner=lambda *_a, **_k: calls.__setitem__(
            "naic", calls["naic"] + 1
        ),
        form_number_shadow_runner=lambda *_a, **_k: calls.__setitem__(
            "form", calls["form"] + 1
        ),
        vin_shadow_runner=lambda *_a, **_k: calls.__setitem__("vin", calls["vin"] + 1),
    )
    assert service.process_pdf(b"document", "key") is result
    assert calls == {
        "baseline": 1,
        "policy": 1,
        "effective": 1,
        "expiration": 1,
        "insured": 1,
        "carrier": 1,
        "underwriter": 1,
        "naic": 1,
        "form": 1,
        "vin": 1,
    }


def test_field_shadow_failures_are_independent_and_baseline_preserved(monkeypatch):
    import core.extraction_service as extraction_service

    success_result = ({"baseline": True}, {}, None)
    monkeypatch.setattr(
        extraction_service, "process_pdf", lambda *_a, **_k: success_result
    )

    survivor_calls = {
        "policy": 0,
        "expiration": 0,
        "insured": 0,
        "carrier": 0,
        "underwriter": 0,
        "naic": 0,
        "form": 0,
        "vin": 0,
    }
    effective_fails = ExtractionService(
        object(),
        candidate_generation_mode="shadow",
        policy_number_shadow_runner=lambda *_a, **_k: survivor_calls.__setitem__(
            "policy", survivor_calls["policy"] + 1
        ),
        effective_date_shadow_runner=lambda *_a, **_k: (_ for _ in ()).throw(
            RuntimeError("effective-date shadow failed")
        ),
        expiration_date_shadow_runner=lambda *_a, **_k: survivor_calls.__setitem__(
            "expiration", survivor_calls["expiration"] + 1
        ),
        insured_name_shadow_runner=lambda *_a, **_k: survivor_calls.__setitem__(
            "insured", survivor_calls["insured"] + 1
        ),
        carrier_name_shadow_runner=lambda *_a, **_k: survivor_calls.__setitem__(
            "carrier", survivor_calls["carrier"] + 1
        ),
        underwriter_name_shadow_runner=lambda *_a, **_k: survivor_calls.__setitem__(
            "underwriter", survivor_calls["underwriter"] + 1
        ),
        naic_number_shadow_runner=lambda *_a, **_k: survivor_calls.__setitem__(
            "naic", survivor_calls["naic"] + 1
        ),
        form_number_shadow_runner=lambda *_a, **_k: survivor_calls.__setitem__(
            "form", survivor_calls["form"] + 1
        ),
        vin_shadow_runner=lambda *_a, **_k: survivor_calls.__setitem__(
            "vin", survivor_calls["vin"] + 1
        ),
    )
    # effective_date raising must not alter baseline nor block the other shadows.
    assert effective_fails.process_pdf(b"document", "key") is success_result
    assert survivor_calls == {
        "policy": 1,
        "expiration": 1,
        "insured": 1,
        "carrier": 1,
        "underwriter": 1,
        "naic": 1,
        "form": 1,
        "vin": 1,
    }

    other_calls = {
        "effective": 0,
        "expiration": 0,
        "insured": 0,
        "carrier": 0,
        "underwriter": 0,
        "naic": 0,
        "form": 0,
        "vin": 0,
    }
    policy_fails = ExtractionService(
        object(),
        candidate_generation_mode="shadow",
        policy_number_shadow_runner=lambda *_a, **_k: (_ for _ in ()).throw(
            RuntimeError("policy-number shadow failed")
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
        underwriter_name_shadow_runner=lambda *_a, **_k: other_calls.__setitem__(
            "underwriter", other_calls["underwriter"] + 1
        ),
        naic_number_shadow_runner=lambda *_a, **_k: other_calls.__setitem__(
            "naic", other_calls["naic"] + 1
        ),
        form_number_shadow_runner=lambda *_a, **_k: other_calls.__setitem__(
            "form", other_calls["form"] + 1
        ),
        vin_shadow_runner=lambda *_a, **_k: other_calls.__setitem__(
            "vin", other_calls["vin"] + 1
        ),
    )
    assert policy_fails.process_pdf(b"document", "key") is success_result
    assert other_calls == {
        "effective": 1,
        "expiration": 1,
        "insured": 1,
        "carrier": 1,
        "underwriter": 1,
        "naic": 1,
        "form": 1,
        "vin": 1,
    }

    error_result = (None, {"usage": 1}, "baseline failed")
    monkeypatch.setattr(extraction_service, "process_pdf", lambda *_a, **_k: error_result)
    no_shadow = ExtractionService(
        object(),
        candidate_generation_mode="shadow",
        policy_number_shadow_runner=lambda *_a, **_k: pytest.fail("policy shadowed"),
        effective_date_shadow_runner=lambda *_a, **_k: pytest.fail("date shadowed"),
        expiration_date_shadow_runner=lambda *_a, **_k: pytest.fail(
            "expiration shadowed"
        ),
        insured_name_shadow_runner=lambda *_a, **_k: pytest.fail("insured shadowed"),
        carrier_name_shadow_runner=lambda *_a, **_k: pytest.fail("carrier shadowed"),
        underwriter_name_shadow_runner=lambda *_a, **_k: pytest.fail(
            "underwriter shadowed"
        ),
        naic_number_shadow_runner=lambda *_a, **_k: pytest.fail("naic shadowed"),
        form_number_shadow_runner=lambda *_a, **_k: pytest.fail("form shadowed"),
        vin_shadow_runner=lambda *_a, **_k: pytest.fail("vin shadowed"),
    )
    assert no_shadow.process_pdf(b"document", "key") is error_result


def test_configuration_fingerprint_is_stable_sha256():
    assert re.fullmatch(r"[0-9a-f]{64}", CONFIGURATION_FINGERPRINT)
    assert CONFIGURATION_FINGERPRINT == hashlib.sha256(
        (
            "effective_date_label_extractor|1.0.0|"
            "labels=effective date|eff date|effectivedate|effdate|"
            "formats=%Y-%m-%d|%m/%d/%Y|"
            "normalize=iso-or-casefold|"
            "validate_year=1990-2100"
        ).encode("utf-8")
    ).hexdigest()


def test_modules_extraction_has_no_application_import():
    import modules.extraction.effective_date_candidates as module

    source = inspect.getsource(module)
    assert "core.application" not in source
    assert "extraction_corrections" not in source


def test_source_document_input_still_validates_sha():
    seen: list[SourceDocumentInput] = []

    def process(source_input: SourceDocumentInput) -> DocumentRepresentation:
        seen.append(source_input)
        return _representation_from_words([["Effective", "Date", "01/15/2024"]])

    shadow.observe_effective_date_shadow(
        b"safe-test-pdf",
        {"policy": {"effective_date": "01/15/2024"}},
        compare=False,
        process=process,
        emit=lambda *_a, **_k: None,
    )
    assert len(seen) == 1
    assert seen[0].source.sha256 == hashlib.sha256(b"safe-test-pdf").hexdigest()
