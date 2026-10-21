"""Provider-free M11 targeted verification contract and pipeline tests."""

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from modules.extraction.products.commercial_auto.profile import COMMERCIAL_AUTO_PROFILE
from modules.extraction.products.commercial_auto.verification import (
    MAX_VERIFICATION_TARGETS,
    TARGETED_VERIFICATION_REQUEST_TYPE,
    VerificationTarget,
    build_targeted_verification_request,
    eligible_verification_targets,
    parse_and_apply_targeted_verification,
)
from modules.extraction.provider import (
    OpaqueDocumentReference,
    StructuredGenerationResult,
    TokenUsage,
)
from modules.extraction.validation import ValidationFinding, ValidationResult

VALID_VIN = "1HGCM82633A004352"


def _payload():
    return {
        "classification": {
            "policy_type": "commercial_auto",
            "document_type": "declarations_page",
        },
        "policy": {"naic_number": "bad-naic"},
        "vehicles": [{"vin": "bad-vin"}],
        "coverages": [],
    }


def test_eligibility_is_allowlisted_ordered_and_capped():
    payload = _payload()
    findings = ValidationResult(
        (
            ValidationFinding("WARNING", "DUPLICATE_VIN", "vehicles[0].vin", "vehicle[0]", "safe"),
            ValidationFinding("ERROR", "INVALID_NAIC", "policy.naic_number", "policy[0]", "safe"),
            ValidationFinding("ERROR", "INVALID_VIN", "vehicles[0].vin", "vehicle[0]", "safe"),
            ValidationFinding(
                "ERROR", "MISSING_POLICY_NUMBER", "policy.policy_number", "policy[0]", "safe"
            ),
            ValidationFinding(
                "ERROR", "INVALID_VIN", "coverages[0].vehicle_vin", "coverage[0]", "safe"
            ),
        )
    )
    targets = eligible_verification_targets(payload, findings)

    assert [target.code for target in targets] == ["INVALID_VIN", "INVALID_NAIC"]
    assert [target.field_path for target in targets] == [
        "vehicles[0].vin",
        "policy.naic_number",
    ]
    assert [target.target_id for target in targets] == ["target-0", "target-1"]

    many = tuple(
        ValidationFinding(
            "ERROR", "INVALID_VIN", f"vehicles[{index}].vin", f"vehicle[{index}]", "safe"
        )
        for index in range(MAX_VERIFICATION_TARGETS + 3)
    )
    many_payload = {"vehicles": [{"vin": "invalid"} for _ in many]}
    assert len(eligible_verification_targets(many_payload, many)) == MAX_VERIFICATION_TARGETS


def test_request_is_neutral_bounded_and_keeps_context_opaque():
    target = VerificationTarget("target-0", "INVALID_VIN", "vehicles[0].vin", "bad-vin")
    document = OpaqueDocumentReference("opaque-document")
    request = build_targeted_verification_request(
        (target,), document=document, correlation_id="corr-verify"
    )

    assert request.request_type == TARGETED_VERIFICATION_REQUEST_TYPE
    assert request.document == document
    assert request.correlation_id == "corr-verify"
    assert request.response_schema["type"] == "ARRAY"
    assert tuple(request.response_schema["items"]["required"]) == (
        "target_id",
        "resolution",
        "document_value",
        "page_number",
    )
    assert request.metadata["target_count"] == 1
    assert "google" not in type(request).__module__


def test_valid_corrections_are_atomic_and_metadata_has_no_values():
    payload = _payload()
    original = deepcopy(payload)
    targets = (
        VerificationTarget("target-0", "INVALID_VIN", "vehicles[0].vin", "bad-vin"),
        VerificationTarget("target-1", "INVALID_NAIC", "policy.naic_number", "bad-naic"),
    )
    text = (
        '[{"target_id":"target-0","resolution":"CORRECTED",'
        f'"document_value":"{VALID_VIN}","page_number":2}},'
        '{"target_id":"target-1","resolution":"CORRECTED",'
        '"document_value":"12345","page_number":1}]'
    )

    result = parse_and_apply_targeted_verification(text, payload, targets, page_count=2)

    assert result.accepted is True
    assert result.corrected_count == 2
    assert [row["status"] for row in result.target_results] == ["CORRECTED", "CORRECTED"]
    assert result.payload["vehicles"][0]["vin"] == VALID_VIN
    assert result.payload["policy"]["naic_number"] == "12345"
    assert payload == original
    assert all(
        value not in str(result.corrections)
        for value in ("bad-vin", "bad-naic", VALID_VIN, "12345")
    )


def test_malformed_or_unusable_output_never_mutates_payload():
    payload = _payload()
    targets = (VerificationTarget("target-0", "INVALID_VIN", "vehicles[0].vin", "bad-vin"),)
    cases = (
        "not-json",
        "[]",
        '[{"target_id":"unknown","resolution":"CORRECTED","document_value":"%s","page_number":1}]'
        % VALID_VIN,
        '[{"target_id":"target-0","resolution":"CORRECTED","document_value":"not-a-vin","page_number":1}]',
        '[{"target_id":"target-0","resolution":"CORRECTED","document_value":"%s","page_number":9}]'
        % VALID_VIN,
    )
    for text in cases:
        original = deepcopy(payload)
        result = parse_and_apply_targeted_verification(text, payload, targets, page_count=2)
        assert result.accepted is False
        assert result.status == "unusable_output"
        assert result.payload == original
        assert payload == original

    accepted = parse_and_apply_targeted_verification(
        '[{"target_id":"target-0","resolution":"CORRECTED","document_value":"%s","page_number":1}]'
        % VALID_VIN,
        payload,
        targets,
        page_count=2,
    )
    assert accepted.accepted is True


def test_verification_request_requires_the_uploaded_document():
    target = VerificationTarget("target-0", "INVALID_NAIC", "policy.naic_number", "bad")
    with pytest.raises(ValueError, match="uploaded document"):
        build_targeted_verification_request((target,))


def test_builder_declares_malformed_vin_and_guard_strips_it_before_the_adapter():
    from modules.extraction import identifier_protection as ip
    from modules.extraction.identifier_detection import KIND_VIN

    malformed = "1HGCM82633AO04352"
    targets = (
        VerificationTarget("target-0", "INVALID_VIN", "vehicles[0].vin", malformed),
        VerificationTarget("target-1", "INVALID_NAIC", "policy.naic_number", "bad-naic"),
    )
    request = build_targeted_verification_request(
        targets, document=OpaqueDocumentReference("opaque-document")
    )
    assert request.identifier_values == ((KIND_VIN, malformed),)

    vault = ip.IdentifierVault()
    inner = MagicMock()
    inner.generate_structured.return_value = StructuredGenerationResult(
        text='{"document_value": "VIN-01H"}'
    )
    result = ip.ProtectedProvider(inner, vault).generate_structured(request)
    sent = inner.generate_structured.call_args.args[0]
    assert malformed not in sent.prompt
    assert "VIN-01H" in sent.prompt
    assert "bad-naic" in sent.prompt
    assert sent.identifier_values == ()
    assert result.text == f'{{"document_value": "{malformed}"}}'


def test_builder_declared_value_masks_json_escaped_spellings():
    import json

    from modules.extraction import identifier_protection as ip
    from modules.extraction.identifier_detection import KIND_VIN

    tricky = 'AB"C\\DÉ123'
    row = {"coverage_code": "COLL", "vehicle_vin": tricky, "limits": {"deductible": 500}}
    targets = (
        VerificationTarget("target-0", "INVALID_VIN", "vehicles[0].vin", tricky),
        VerificationTarget(
            "target-1",
            "COVERAGE_SOURCE_CHECK",
            "coverages.COLL",
            {
                "allowed_codes": ["COLL"],
                "rows": [row],
                "source_pages": [1],
                "vehicle_vins": [tricky],
            },
        ),
    )
    request = build_targeted_verification_request(
        targets, document=OpaqueDocumentReference("opaque-document")
    )
    assert request.identifier_values == ((KIND_VIN, tricky),)
    encoded = json.dumps(tricky, ensure_ascii=True)[1:-1]
    doubled = json.dumps(encoded, ensure_ascii=True)[1:-1]
    assert doubled in request.prompt

    vault = ip.IdentifierVault()
    inner = MagicMock()
    inner.generate_structured.return_value = StructuredGenerationResult(
        text='{"document_value": "VIN-01H"}'
    )
    result = ip.ProtectedProvider(inner, vault).generate_structured(request)
    sent = inner.generate_structured.call_args.args[0]
    for spelling in (tricky, encoded, doubled):
        assert spelling not in sent.prompt
    assert "VIN-01H" in sent.prompt
    assert sent.identifier_values == ()
    assert result.text == json.dumps({"document_value": tricky})


def test_declared_prefix_value_does_not_block_a_later_declared_value():
    import json

    from modules.extraction import identifier_protection as ip
    from modules.extraction.identifier_detection import KIND_VIN

    short = "1HGCM82633A00435"
    full = "1HGCM82633A004352"
    row = {"coverage_code": "COLL", "vehicle_vin": full, "limits": {"deductible": 500}}
    targets = (
        VerificationTarget("target-0", "INVALID_VIN", "vehicles[0].vin", short),
        VerificationTarget(
            "target-1",
            "COVERAGE_SOURCE_CHECK",
            "coverages.COLL",
            {
                "allowed_codes": ["COLL"],
                "rows": [row],
                "source_pages": [1],
                "vehicle_vins": [full],
            },
        ),
    )
    request = build_targeted_verification_request(
        targets, document=OpaqueDocumentReference("opaque-document")
    )
    assert request.identifier_values == ((KIND_VIN, short), (KIND_VIN, full))

    vault = ip.IdentifierVault()
    inner = MagicMock()

    def respond(_request):
        return StructuredGenerationResult(
            text='{"a":"%s","b":"%s"}'
            % (
                vault.lookup_token(short, KIND_VIN),
                vault.lookup_token(full, KIND_VIN),
            )
        )

    inner.generate_structured.side_effect = respond
    result = ip.ProtectedProvider(inner, vault).generate_structured(request)
    sent = inner.generate_structured.call_args.args[0]
    assert short not in sent.prompt
    assert full not in sent.prompt
    assert vault.lookup_token(short, KIND_VIN) != vault.lookup_token(full, KIND_VIN)
    assert result.text == json.dumps({"a": short, "b": full}, separators=(",", ":"))


def test_builder_skips_null_bool_and_non_scalar_target_values():
    targets = (
        VerificationTarget("target-0", "INVALID_VIN", "vehicles[0].vin", None),
        VerificationTarget("target-1", "INVALID_VIN", "vehicles[1].vin", True),
        VerificationTarget("target-2", "INVALID_VIN", "vehicles[2].vin", {"vin": "x"}),
    )
    request = build_targeted_verification_request(
        targets, document=OpaqueDocumentReference("opaque-document")
    )
    assert request.identifier_values == ()


@pytest.mark.parametrize("placeholder", ["TBD", "UNK", "123", "Vehicle", "bad-vin"])
def test_placeholder_vins_are_not_declared_and_the_guard_sends_the_pass(placeholder):
    from modules.extraction import identifier_protection as ip

    targets = (
        VerificationTarget("target-0", "INVALID_VIN", "vehicles[0].vin", placeholder),
        VerificationTarget("target-1", "INVALID_NAIC", "policy.naic_number", "bad-naic"),
    )
    request = build_targeted_verification_request(
        targets, document=OpaqueDocumentReference("opaque-document")
    )
    assert request.identifier_values == ()

    inner = MagicMock()
    inner.generate_structured.return_value = StructuredGenerationResult(text="[]")
    ip.ProtectedProvider(inner, ip.IdentifierVault()).generate_structured(request)
    sent = inner.generate_structured.call_args.args[0]
    # Nothing was tokenized, so ordinary words such as "vehicle" survive.
    assert sent.prompt == request.prompt


def test_placeholder_vin_does_not_cancel_the_verification_pass():
    from modules.extraction import identifier_protection as ip
    from modules.extraction.extraction_types import ExtractionContext
    from modules.extraction.pipeline import ExtractionPipeline

    inner = MagicMock()
    inner.last_call_retries.return_value = 0
    inner.retries_for.return_value = 0
    inner.generate_structured.return_value = StructuredGenerationResult(text="[]")
    pipeline = object.__new__(ExtractionPipeline)
    pipeline._provider = inner
    pipeline.run_service = MagicMock()
    pipeline.usage_service = MagicMock()
    context = ExtractionContext(
        file_bytes=b"", file_hash="placeholder-vin", correlation_id="corr-placeholder-vin"
    )
    payload = _payload()
    payload["vehicles"][0]["vin"] = "TBD"
    initial = COMMERCIAL_AUTO_PROFILE.validate_result(payload, context, None)
    assert [
        (target.code, target.current_value)
        for target in eligible_verification_targets(payload, initial)
    ] == [("INVALID_VIN", "TBD"), ("INVALID_NAIC", "bad-naic")]

    pipeline._run_targeted_verification(
        payload,
        context,
        COMMERCIAL_AUTO_PROFILE,
        initial,
        page_count=2,
        uploaded_file=OpaqueDocumentReference("document-ref"),
        transport=ip.ProtectedProvider(inner, ip.IdentifierVault()),
    )

    inner.generate_structured.assert_called_once()
    assert payload["verification"]["status"] != "provider_failed"


def test_builder_declares_coverage_vehicle_vins_including_nested_rows():
    from modules.extraction.identifier_detection import KIND_VIN

    target = VerificationTarget(
        "target-0",
        "COVERAGE_SOURCE_CHECK",
        "coverages.COLL",
        {
            "allowed_codes": ["COLL"],
            "rows": [
                {
                    "coverage_code": "COLL",
                    "vehicle_vin": "1HGCM82633A004352",
                    "limits": {"deductible": 500},
                },
                {"coverage_code": "COLL", "vehicle_vin": None, "limits": {"deductible": 1000}},
            ],
            "source_pages": [1],
            "vehicle_vins": ["1HGCM82633A004352", "3AKJHHDR5MSMN1234", "1HGCM82633A004352"],
        },
    )
    request = build_targeted_verification_request(
        (target,), document=OpaqueDocumentReference("opaque-document")
    )
    assert request.identifier_values == (
        (KIND_VIN, "1HGCM82633A004352"),
        (KIND_VIN, "3AKJHHDR5MSMN1234"),
    )


def test_cache_hit_resets_current_usage_without_losing_prior_correction_provenance():
    from modules.extraction.pipeline import ExtractionPipeline
    from modules.extraction.products.commercial_auto.profile import COMMERCIAL_AUTO_PROFILE

    cached = {
        "verification": {
            "used_in_current_run": True,
            "status": "corrected",
            "target_count": 1,
            "corrected_count": 1,
            "verifier": {
                "corrections": [
                    {
                        "target_id": "target-0",
                        "field_path": "vehicles[0].vin",
                        "validation_code": "INVALID_VIN",
                        "source_stage": "targeted_verification",
                        "page_number": 2,
                    }
                ]
            },
        }
    }

    ExtractionPipeline._mark_cached_verification(cached, COMMERCIAL_AUTO_PROFILE)

    assert cached["verification"]["used_in_current_run"] is False
    assert cached["verification"]["call_count"] == 0
    assert cached["verification"]["usage"]["cost"] == 0.0
    assert cached["verification"]["verifier"]["prior_corrections"] == [
        {
            "target_id": "target-0",
            "field_path": "vehicles[0].vin",
            "validation_code": "INVALID_VIN",
            "source_stage": "targeted_verification",
            "page_number": 2,
        }
    ]
    assert cached["verification"]["prior_run"]["status"] == "corrected"


def _processor():
    processor = MagicMock()
    processor.get_hash.return_value = "m11-verification-hash"
    processor.get_page_count.return_value = 2
    processor.early_page_text_lower.return_value = "carrier declarations page"
    processor.early_page_text.return_value = "carrier declarations page"
    return processor


def _decision():
    from modules.extraction.document_routing import RoutingDecision

    return RoutingDecision(
        classification={
            "document_type": "declarations_page",
            "policy_type": "commercial_auto",
            "confidence": "high",
        },
        scoped_policy_type="commercial_auto",
        extraction_goal="full_policy",
        extractable=True,
        skip_reason="text_hints",
    )


def _pipeline_patches(cache, processor, assembled, profile, *, initial_response=None):
    return [
        patch("modules.extraction.pipeline.ExtractionCache", return_value=cache),
        patch("modules.extraction.pipeline.PdfProcessor", return_value=processor),
        patch("modules.extraction.pipeline.resolve_routing", return_value=_decision()),
        patch("modules.extraction.pipeline.routing_needs_llm_classifier", return_value=False),
        patch("modules.extraction.pipeline.get_product_profile", return_value=profile),
        patch(
            "modules.extraction.pipeline.build_carrier_context",
            return_value=SimpleNamespace(carrier_hint_block="", unreliable_fields=[]),
        ),
        patch(
            "modules.extraction.pipeline.invoke_extraction",
            return_value=initial_response or StructuredGenerationResult(text="{}"),
        ),
        patch("modules.extraction.pipeline.parse_json_response", return_value={"policy": {}}),
        patch("modules.extraction.pipeline.apply_parsed_extraction", return_value=None),
        patch("modules.extraction.pipeline.assemble_extraction_result", return_value=assembled),
        patch("modules.extraction.pipeline.collect_coverage_text_signals", return_value=[]),
        patch("modules.extraction.pipeline.audit_coverage_signal_gaps", return_value=[]),
        patch("modules.extraction.pipeline.build_field_evidence", return_value={}),
    ]


class _CountingCommercialAutoProfile:
    def __init__(self):
        from modules.extraction.products.commercial_auto.profile import COMMERCIAL_AUTO_PROFILE

        self.validation_calls = 0
        self._profile = COMMERCIAL_AUTO_PROFILE

    def compact_registry_json(self):
        return self._profile.compact_registry_json()

    def validate_result(self, final_result, context=None, processor=None):
        self.validation_calls += 1
        return self._profile.validate_result(final_result, context, processor)

    verification_targets = COMMERCIAL_AUTO_PROFILE.verification_targets
    build_targeted_verification_request = (
        COMMERCIAL_AUTO_PROFILE.build_targeted_verification_request
    )
    apply_targeted_verification = COMMERCIAL_AUTO_PROFILE.apply_targeted_verification
    verification_metadata = COMMERCIAL_AUTO_PROFILE.verification_metadata


def _run_profiled_pipeline(
    mock_db_session,
    *,
    assembled,
    profile,
    verifier_response=None,
    initial_response=None,
):
    cache = MagicMock()
    cache.get.return_value = None
    processor = _processor()
    transport = MagicMock()
    transport.upload_document.return_value = OpaqueDocumentReference("document-ref")
    transport.last_call_retries.return_value = 0
    transport.retries_for.return_value = 0
    transport.generate_structured.return_value = verifier_response or StructuredGenerationResult(
        text="not-json"
    )
    from modules.extraction.pipeline import ExtractionPipeline

    pipeline = ExtractionPipeline(session=mock_db_session, provider=transport)
    patches = _pipeline_patches(
        cache,
        processor,
        assembled,
        profile,
        initial_response=initial_response,
    )
    for context in patches:
        context.__enter__()
    try:
        data, usage, error = pipeline.run(b"%PDF-m11", force_refresh=True)
    finally:
        for context in reversed(patches):
            context.__exit__(None, None, None)
    return data, usage, error, transport


def test_pipeline_makes_one_batched_call_and_validates_once_after_it(
    mock_db_session, passthrough_identifier_protection
):
    from modules.extraction.pipeline import ExtractionPipeline
    from modules.extraction.products.commercial_auto.profile import COMMERCIAL_AUTO_PROFILE

    cache = MagicMock()
    cache.get.return_value = None
    processor = _processor()
    transport = MagicMock()
    transport.upload_document.return_value = OpaqueDocumentReference("document-ref")
    transport.last_call_retries.return_value = 0
    transport.retries_for.return_value = 0
    transport.generate_structured.return_value = StructuredGenerationResult(
        text=(
            '[{"target_id":"target-0","resolution":"CORRECTED",'
            f'"document_value":"{VALID_VIN}","page_number":2}},'
            '{"target_id":"target-1","resolution":"CORRECTED",'
            '"document_value":"12345","page_number":1}]'
        ),
        usage=TokenUsage(input_tokens=10, output_tokens=4, total_tokens=14),
        latency_ms=17,
    )
    pipeline = ExtractionPipeline(session=mock_db_session, provider=transport)
    assembled = _payload()
    assembled["policy"]["policy_number"] = "POL-1"
    patches = _pipeline_patches(cache, processor, assembled, COMMERCIAL_AUTO_PROFILE)
    for context in patches:
        context.__enter__()
    try:
        data, usage, error = pipeline.run(b"%PDF-m11", force_refresh=True)
    finally:
        for context in reversed(patches):
            context.__exit__(None, None, None)

    assert error is None
    assert usage["total_tokens"] == 14
    assert data["vehicles"][0]["vin"] == VALID_VIN
    assert data["policy"]["naic_number"] == "12345"
    # The passthrough vault holds no tokens, so the verifier's echoed
    # document_value (a valid VIN) is flagged as an unprotected value.
    assert data["validation"]["summary"]["total_count"] == 1
    assert (
        data["validation"]["summary"]["reason_code_counts"].get(
            "PROTECTION_UNPROTECTED_VALUE_RETURNED"
        )
        == 1
    )
    assert data["verification"]["used_in_current_run"] is True
    assert data["verification"]["call_count"] == 1
    assert data["verification"]["corrected_count"] == 2
    assert [row["status"] for row in data["verification"]["target_results"]] == [
        "CORRECTED",
        "CORRECTED",
    ]
    assert data["verification"]["usage"]["latency_ms"] == 17
    transport.generate_structured.assert_called_once()
    assert (
        transport.generate_structured.call_args.args[0].request_type
        == TARGETED_VERIFICATION_REQUEST_TYPE
    )
    from core.database import ExtractionRun

    saved = mock_db_session.get(ExtractionRun, data["_extraction_run_id"])
    assert (
        len([step for step in saved.steps_json if step["name"] == "deterministic_validation"]) == 2
    )
    assert saved.quality_flags_json["system_review_disposition"] == "REVIEW"
    assert saved.quality_flags_json["system_reason_codes"] == [
        "PROTECTION_UNPROTECTED_VALUE_RETURNED"
    ]
    assert saved.quality_flags_json["verification"]["corrected_count"] == 2


def test_ineligible_findings_skip_verifier_and_validate_once(
    mock_db_session, passthrough_identifier_protection
):
    profile = _CountingCommercialAutoProfile()
    payload = _payload()
    payload["policy"]["policy_number"] = "POL-1"
    payload["policy"]["naic_number"] = "12345"
    payload["vehicles"] = [{"vin": VALID_VIN}, {"vin": VALID_VIN}]

    data, _usage, error, transport = _run_profiled_pipeline(
        mock_db_session,
        assembled=payload,
        profile=profile,
    )

    assert error is None
    assert profile.validation_calls == 1
    transport.generate_structured.assert_not_called()
    assert data["verification"]["eligible"] is False
    assert data["verification"]["call_count"] == 0
    assert data["verification"]["status"] == "not_eligible"


def test_unusable_verifier_output_keeps_invalid_values_and_blocks_once(
    mock_db_session, passthrough_identifier_protection
):
    profile = _CountingCommercialAutoProfile()
    payload = _payload()
    payload["policy"]["policy_number"] = "POL-1"
    original_vin = payload["vehicles"][0]["vin"]
    original_naic = payload["policy"]["naic_number"]
    verifier_response = StructuredGenerationResult(
        text="not-json",
        usage=TokenUsage(input_tokens=7, output_tokens=3, total_tokens=10),
        latency_ms=23,
    )

    data, _usage, error, transport = _run_profiled_pipeline(
        mock_db_session,
        assembled=payload,
        profile=profile,
        verifier_response=verifier_response,
    )

    assert error is None
    assert profile.validation_calls == 2
    assert transport.generate_structured.call_count == 1
    assert data["vehicles"][0]["vin"] == original_vin
    assert data["policy"]["naic_number"] == original_naic
    assert data["validation"]["summary"]["reason_code_counts"] == {
        "INVALID_NAIC": 1,
        "INVALID_VIN": 1,
    }
    assert data["verification"]["status"] == "unusable_output"
    assert data["verification"]["call_count"] == 1

    from core.database import ExtractionRun

    saved = mock_db_session.get(ExtractionRun, data["_extraction_run_id"])
    assert saved.quality_flags_json["system_review_disposition"] == "BLOCK"
    assert saved.quality_flags_json["system_reason_codes"] == [
        "INVALID_VIN",
        "INVALID_NAIC",
    ]
    assert (
        len([step for step in saved.steps_json if step["name"] == "deterministic_validation"]) == 2
    )


def test_initial_and_verifier_usage_totals_and_verifier_telemetry_persisted(
    mock_db_session, passthrough_identifier_protection
):
    from core.application.usage_service import UsageService
    from core.database import ExtractionRun
    from core.extraction_contract import EXTRACTION_MODEL

    profile = _CountingCommercialAutoProfile()
    payload = _payload()
    payload["policy"]["policy_number"] = "POL-1"
    initial_response = StructuredGenerationResult(
        text="{}",
        usage=TokenUsage(
            input_tokens=100,
            cached_input_tokens=20,
            output_tokens=10,
            total_tokens=110,
        ),
        latency_ms=31,
    )
    verifier_response = StructuredGenerationResult(
        text="not-json",
        usage=TokenUsage(
            input_tokens=10,
            cached_input_tokens=2,
            output_tokens=5,
            total_tokens=15,
        ),
        latency_ms=17,
    )

    data, usage, error, _transport = _run_profiled_pipeline(
        mock_db_session,
        assembled=payload,
        profile=profile,
        verifier_response=verifier_response,
        initial_response=initial_response,
    )

    pricing = UsageService.PRICING[EXTRACTION_MODEL]
    expected_initial_cost = (
        80 * pricing["input"] + 20 * pricing["cached_input"] + 10 * pricing["output"]
    )
    expected_verifier_cost = (
        8 * pricing["input"] + 2 * pricing["cached_input"] + 5 * pricing["output"]
    )
    expected_total_cost = expected_initial_cost + expected_verifier_cost

    assert error is None
    assert usage["prompt_tokens"] == 110
    assert usage["cached_content_tokens"] == 22
    assert usage["output_tokens"] == 15
    assert usage["total_tokens"] == 125
    assert usage["cost"] == pytest.approx(expected_total_cost)

    saved = mock_db_session.get(ExtractionRun, data["_extraction_run_id"])
    assert saved.input_tokens == 110
    assert saved.cached_input_tokens == 22
    assert saved.output_tokens == 15
    assert saved.total_tokens == 125
    assert saved.cost == pytest.approx(expected_total_cost)
    persisted_verifier_usage = saved.quality_flags_json["verification"]["usage"]
    assert persisted_verifier_usage == {
        "input_tokens": 10,
        "cached_input_tokens": 2,
        "output_tokens": 5,
        "total_tokens": 15,
        "cost": pytest.approx(expected_verifier_cost),
        "latency_ms": 17,
        "retries": 0,
    }


def test_full_cache_hit_skips_provider_and_resets_current_verifier_usage(
    mock_db_session, passthrough_identifier_protection
):
    from core.database import ExtractionRun
    from modules.extraction.pipeline import ExtractionPipeline

    cached = _payload()
    cached["policy"]["policy_number"] = "POL-1"
    cached["policy"]["naic_number"] = "12345"
    cached["vehicles"][0]["vin"] = VALID_VIN
    cached["verification"] = {
        "used_in_current_run": True,
        "status": "corrected",
        "target_count": 1,
        "corrected_count": 1,
        "initial_extraction": {
            "target_count": 1,
            "reason_codes": ["INVALID_VIN"],
            "field_paths": ["vehicles[0].vin"],
        },
        "verifier": {
            "corrections": [
                {
                    "target_id": "target-0",
                    "field_path": "vehicles[0].vin",
                    "validation_code": "INVALID_VIN",
                    "source_stage": "targeted_verification",
                    "page_number": 2,
                }
            ]
        },
    }
    cache = MagicMock()
    cache.get.return_value = cached
    processor = _processor()
    transport = MagicMock()
    transport.last_call_retries.return_value = 0
    transport.retries_for.return_value = 0
    pipeline = ExtractionPipeline(session=mock_db_session, provider=transport)

    with (
        patch("modules.extraction.pipeline.ExtractionCache", return_value=cache),
        patch("modules.extraction.pipeline.PdfProcessor", return_value=processor),
    ):
        data, usage, error = pipeline.run(b"%PDF-cache-hit", force_refresh=False)

    assert error is None
    assert usage["source"] == "cache"
    assert usage["cost"] == 0
    transport.upload_document.assert_not_called()
    transport.generate_structured.assert_not_called()
    transport.delete_document.assert_not_called()
    assert data["verification"]["used_in_current_run"] is False
    assert data["verification"]["current_run"]["call_count"] == 0
    assert data["verification"]["verifier"]["usage"]["cost"] == 0.0
    assert data["verification"]["verifier"]["prior_corrections"] == [
        {
            "target_id": "target-0",
            "field_path": "vehicles[0].vin",
            "validation_code": "INVALID_VIN",
            "source_stage": "targeted_verification",
            "page_number": 2,
        }
    ]

    saved = mock_db_session.get(ExtractionRun, data["_extraction_run_id"])
    assert saved.cost == 0.0
    assert saved.quality_flags_json["verification"]["usage"]["cost"] == 0.0


def test_provider_failure_attempts_once_and_revalidates_once_without_mutation():
    from modules.extraction.extraction_types import ExtractionContext
    from modules.extraction.pipeline import ExtractionPipeline
    from modules.extraction.products.commercial_auto.profile import COMMERCIAL_AUTO_PROFILE

    class CountingProfile:
        def __init__(self):
            self.validation_calls = 0

        def validate_result(self, final_result, context=None, processor=None):
            self.validation_calls += 1
            return COMMERCIAL_AUTO_PROFILE.validate_result(final_result, context, processor)

        verification_targets = COMMERCIAL_AUTO_PROFILE.verification_targets
        build_targeted_verification_request = (
            COMMERCIAL_AUTO_PROFILE.build_targeted_verification_request
        )
        apply_targeted_verification = COMMERCIAL_AUTO_PROFILE.apply_targeted_verification
        verification_metadata = COMMERCIAL_AUTO_PROFILE.verification_metadata

    profile = CountingProfile()
    pipeline = object.__new__(ExtractionPipeline)
    transport = MagicMock()
    transport.last_call_retries.return_value = 0
    transport.retries_for.return_value = 0
    transport.generate_structured.side_effect = RuntimeError("offline test transport")
    pipeline._provider = transport
    pipeline.run_service = MagicMock()
    pipeline.usage_service = MagicMock()
    context = ExtractionContext(
        file_bytes=b"", file_hash="m11-provider-failure", correlation_id="corr-provider-failure"
    )
    payload = _payload()
    original = deepcopy(payload)
    initial = profile.validate_result(payload, context, None)

    final = pipeline._run_targeted_verification(
        payload,
        context,
        profile,
        initial,
        page_count=2,
        uploaded_file=OpaqueDocumentReference("document-ref"),
    )

    assert profile.validation_calls == 2
    assert transport.generate_structured.call_count == 1
    assert payload["vehicles"][0]["vin"] == original["vehicles"][0]["vin"]
    assert payload["policy"]["naic_number"] == original["policy"]["naic_number"]
    assert final.summary["total_count"] == initial.summary["total_count"]
    assert payload["verification"]["status"] == "provider_failed"
    assert payload["verification"]["call_count"] == 1


def test_request_build_failure_keeps_initial_result_and_revalidates():
    from modules.extraction.extraction_types import ExtractionContext
    from modules.extraction.pipeline import ExtractionPipeline
    from modules.extraction.products.commercial_auto.profile import COMMERCIAL_AUTO_PROFILE

    class BrokenRequestProfile:
        def __init__(self):
            self.validation_calls = 0

        def validate_result(self, final_result, context=None, processor=None):
            self.validation_calls += 1
            return COMMERCIAL_AUTO_PROFILE.validate_result(final_result, context, processor)

        def build_targeted_verification_request(self, *args, **kwargs):
            raise ValueError("request unavailable")

        verification_targets = COMMERCIAL_AUTO_PROFILE.verification_targets
        apply_targeted_verification = COMMERCIAL_AUTO_PROFILE.apply_targeted_verification
        verification_metadata = COMMERCIAL_AUTO_PROFILE.verification_metadata

    profile = BrokenRequestProfile()
    provider = MagicMock()
    provider.retries_for.return_value = 0
    provider.last_call_retries.return_value = 0
    pipeline = object.__new__(ExtractionPipeline)
    pipeline._provider = provider
    pipeline.run_service = MagicMock()
    pipeline.usage_service = MagicMock()
    context = ExtractionContext(
        file_bytes=b"",
        file_hash="m11-request-failure",
        correlation_id="corr-request-failure",
    )
    payload = _payload()
    original = deepcopy(payload)
    initial = profile.validate_result(payload, context, None)

    final = pipeline._run_targeted_verification(
        payload,
        context,
        profile,
        initial,
        page_count=2,
        uploaded_file=OpaqueDocumentReference("document-ref"),
    )

    assert profile.validation_calls == 2
    provider.generate_structured.assert_not_called()
    assert final.summary["total_count"] == initial.summary["total_count"]
    assert payload["vehicles"] == original["vehicles"]
    assert payload["policy"] == original["policy"]
    assert payload["verification"]["status"] == "unusable_output"
    assert payload["verification"]["call_count"] == 0
    assert payload["verification"]["usage"]["total_tokens"] == 0


def test_coverage_verification_replaces_only_target_rows_and_checks_vehicle_identity():
    import json

    from core.coverage_normalization import enrich_coverage_from_registry

    other_vin = "1HGCM82633A004353"
    rows = [
        enrich_coverage_from_registry(
            {
                "coverage_code": "COMP",
                "limits": {},
                "deductible": 500,
                "vehicle_vin": vin,
                "source_annotation": "schedule",
            }
        )
        for vin in (VALID_VIN, other_vin)
    ]
    payload = {
        "policy": {},
        "vehicles": [{"vin": VALID_VIN}, {"vin": other_vin}],
        "coverages": rows,
    }
    targets = eligible_verification_targets(payload, ValidationResult())
    assert len(targets) == 1
    replacement = {
        "target_id": targets[0].target_id,
        "resolution": "CORRECTED",
        "document_value": None,
        "page_number": 1,
        "coverage_rows": [rows[1]],
    }
    result = parse_and_apply_targeted_verification(
        json.dumps([replacement]), payload, targets, page_count=2
    )
    assert result.accepted
    assert result.payload["coverages"] == [rows[1]]
    assert payload["coverages"] == rows
    for field, value in (
        ("deductible", -500),
        ("vehicle_vin", "1HGCM82633A004354"),
        ("coverage_code", "GAP"),
    ):
        invalid = deepcopy(replacement)
        invalid["coverage_rows"][0][field] = value
        rejected = parse_and_apply_targeted_verification(
            json.dumps([invalid]), payload, targets, page_count=2
        )
        assert not rejected.accepted
        assert rejected.payload == payload


def test_state_form_verification_uses_registry_and_keeps_rejection_provenance():
    import json

    from core.coverage_normalization import enrich_coverage_from_registry

    payload = {
        "policy": {},
        "vehicles": [],
        "coverages": [
            enrich_coverage_from_registry(
                {"coverage_code": "UM_BI", "limits": {}, "limit_descriptor": "See State Forms"}
            )
        ],
        "extraction_audit": {
            "rejected_coverages": [{"coverage_code": "UM_CSL", "reason": "Forbidden limit keys"}]
        },
    }
    targets = eligible_verification_targets(payload, ValidationResult())
    assert len(targets) == 1
    result = parse_and_apply_targeted_verification(
        json.dumps(
            [
                {
                    "target_id": targets[0].target_id,
                    "resolution": "CORRECTED",
                    "document_value": None,
                    "page_number": 18,
                    "coverage_rows": [
                        {
                            "coverage_code": "UM_CSL",
                            "limits": {"combined_single_limit": 85000},
                            "deductible": None,
                            "vehicle_vin": None,
                        }
                    ],
                }
            ]
        ),
        payload,
        targets,
        page_count=23,
    )
    assert result.accepted
    assert result.payload["coverages"][0]["limits"] == {"combined_single_limit": 85000}
    assert result.payload["extraction_audit"]["rejected_coverages"][0]["resolved_by_verification"]
    assert "85,000" in result.payload["policy"]["um_uim_limit"]
    assert "85,000" not in str(result.corrections)


def test_verifier_consolidates_identical_policy_rows_but_rejects_conflicting_amounts():
    import json

    row = {
        "coverage_code": "NTL",
        "limits": {"per_occurrence": 1000000},
        "deductible": None,
        "vehicle_vin": None,
    }
    payload = {
        "vehicles": [{"vin": VALID_VIN}],
        "policy": {},
        "coverages": [row, {**row, "vehicle_vin": VALID_VIN}],
    }
    targets = eligible_verification_targets(payload, ValidationResult())
    response = [
        {
            "target_id": targets[0].target_id,
            "resolution": "CORRECTED",
            "document_value": None,
            "page_number": 1,
            "coverage_rows": deepcopy(payload["coverages"]),
        }
    ]
    result = parse_and_apply_targeted_verification(
        json.dumps(response), payload, targets, page_count=2
    )
    assert result.accepted and len(result.payload["coverages"]) == 1
    assert result.payload["coverages"][0]["vehicle_vin"] is None
    response[0]["coverage_rows"][1]["limits"] = {"per_occurrence": 500000}
    rejected = parse_and_apply_targeted_verification(
        json.dumps(response), payload, targets, page_count=2
    )
    assert not rejected.accepted and rejected.payload == payload
    partial = {
        "vehicles": [],
        "coverages": [{"coverage_code": "UM_BI", "limits": {"per_accident": 85000}}],
    }
    assert len(eligible_verification_targets(partial, ValidationResult())) == 1
