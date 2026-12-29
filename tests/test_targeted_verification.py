"""Provider-free M11 targeted verification contract and pipeline tests."""

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from policyextract.pipeline.cache_version import product_module_identity
from policyextract.products.commercial_auto.profile import COMMERCIAL_AUTO_PROFILE
from policyextract.products.commercial_auto.verification import (
    MAX_VERIFICATION_TARGETS,
    TARGETED_VERIFICATION_REQUEST_TYPE,
    VerificationTarget,
    build_targeted_verification_request,
    eligible_verification_targets,
    parse_and_apply_targeted_verification,
)
from policyextract.providers.base import (
    OpaqueDocumentReference,
    StructuredGenerationResult,
    TokenUsage,
)
from policyextract.validation import ValidationFinding, ValidationResult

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


def test_cache_hit_resets_current_usage_without_losing_prior_correction_provenance():
    from modules.extraction.pipeline import ExtractionPipeline
    from policyextract.products.commercial_auto.profile import COMMERCIAL_AUTO_PROFILE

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
    from policyextract.routing import RoutingDecision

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
        patch("policyextract.pipeline.runner.resolve_routing", return_value=_decision()),
        patch("policyextract.pipeline.runner.routing_needs_llm_classifier", return_value=False),
        patch("policyextract.pipeline.runner.get_product_profile", return_value=profile),
        patch(
            "policyextract.pipeline.runner.build_carrier_context",
            return_value=SimpleNamespace(carrier_hint_block="", unreliable_fields=[]),
        ),
        patch(
            "policyextract.pipeline.runner.invoke_extraction",
            return_value=initial_response or StructuredGenerationResult(text="{}"),
        ),
        patch("policyextract.pipeline.runner.parse_json_response", return_value={"policy": {}}),
        patch("policyextract.pipeline.runner.apply_parsed_extraction", return_value=None),
        patch("policyextract.pipeline.runner.assemble_extraction_result", return_value=assembled),
        patch("policyextract.pipeline.runner.collect_coverage_text_signals", return_value=[]),
        patch("policyextract.pipeline.runner.audit_coverage_signal_gaps", return_value=[]),
        patch("policyextract.pipeline.runner.build_field_evidence", return_value={}),
    ]


class _CountingCommercialAutoProfile:
    def __init__(self):
        from policyextract.products.commercial_auto.profile import COMMERCIAL_AUTO_PROFILE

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


def test_pipeline_makes_one_batched_call_and_validates_once_after_it(mock_db_session):
    from modules.extraction.pipeline import ExtractionPipeline
    from policyextract.products.commercial_auto.profile import COMMERCIAL_AUTO_PROFILE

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
    assembled["policy"].update(
        {
            "carrier_name": "Example Mutual",
            "policy_number": "POL-1",
            "effective_date": "2026-01-01",
            "expiration_date": "2027-01-01",
            "insured_name": "Example Trucking LLC",
        }
    )
    assembled["coverages"] = [
        {
            "coverage_code": "AUTO_LIAB_CSL",
            "family": "auto_liability",
            "limit_structure": "csl",
            "limits": {"combined_single_limit": 1000000},
        }
    ]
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
    assert data["validation"]["summary"]["total_count"] == 0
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
    assert saved.quality_flags_json["system_review_disposition"] == "PASS"
    assert saved.quality_flags_json["system_reason_codes"] == []
    assert saved.quality_flags_json["verification"]["corrected_count"] == 2


def test_ineligible_findings_skip_verifier_and_validate_once(mock_db_session):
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


def test_unusable_verifier_output_keeps_invalid_values_and_blocks_once(mock_db_session):
    profile = _CountingCommercialAutoProfile()
    payload = _payload()
    payload["policy"].update(
        {
            "carrier_name": "Example Mutual",
            "policy_number": "POL-1",
            "effective_date": "2026-01-01",
            "expiration_date": "2027-01-01",
            "insured_name": "Example Trucking LLC",
        }
    )
    payload["coverages"] = [
        {
            "coverage_code": "AUTO_LIAB_CSL",
            "family": "auto_liability",
            "limit_structure": "csl",
            "limits": {"combined_single_limit": 1000000},
        }
    ]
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
        "VERIFICATION_INCOMPLETE": 1,
    }
    assert data["verification"]["status"] == "unusable_output"
    assert data["verification"]["call_count"] == 1

    from core.database import ExtractionRun

    saved = mock_db_session.get(ExtractionRun, data["_extraction_run_id"])
    assert saved.quality_flags_json["system_review_disposition"] == "BLOCK"
    assert saved.quality_flags_json["system_reason_codes"] == [
        "INVALID_VIN",
        "INVALID_NAIC",
        "VERIFICATION_INCOMPLETE",
    ]
    assert (
        len([step for step in saved.steps_json if step["name"] == "deterministic_validation"]) == 2
    )


def test_initial_and_verifier_usage_totals_and_verifier_telemetry_persisted(
    mock_db_session,
):
    from core.application.usage_service import UsageService
    from core.database import ExtractionRun
    from policyextract.contract import EXTRACTION_MODEL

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
    mock_db_session,
):
    from core.database import ExtractionRun
    from modules.extraction.pipeline import ExtractionPipeline

    cached = _payload()
    cached["policy"]["policy_number"] = "POL-1"
    cached["policy"]["naic_number"] = "12345"
    cached["vehicles"][0]["vin"] = VALID_VIN
    # A cached result carries the identity of the product module that wrote it
    # (Milestone 3d); without it the runner treats the entry as a miss.
    cached["product_module"] = product_module_identity("commercial_auto")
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
    from modules.extraction.pipeline import ExtractionPipeline, SoftTimeLimitExceeded
    from policyextract.pipeline.extraction_types import ExtractionContext
    from policyextract.products.commercial_auto.profile import COMMERCIAL_AUTO_PROFILE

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
    pipeline._reraise = (SoftTimeLimitExceeded,)
    pipeline._observer = MagicMock()
    pipeline._usage_meter = MagicMock()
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
    assert final.summary["total_count"] == initial.summary["total_count"] + 1
    assert final.summary["reason_code_counts"]["VERIFICATION_INCOMPLETE"] == 1
    assert payload["verification"]["status"] == "provider_failed"
    assert payload["verification"]["call_count"] == 1


def test_request_build_failure_keeps_initial_result_and_revalidates():
    from modules.extraction.pipeline import ExtractionPipeline, SoftTimeLimitExceeded
    from policyextract.pipeline.extraction_types import ExtractionContext
    from policyextract.products.commercial_auto.profile import COMMERCIAL_AUTO_PROFILE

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
    pipeline._reraise = (SoftTimeLimitExceeded,)
    pipeline._observer = MagicMock()
    pipeline._usage_meter = MagicMock()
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
    assert final.summary["total_count"] == initial.summary["total_count"] + 1
    assert final.summary["reason_code_counts"]["VERIFICATION_INCOMPLETE"] == 1
    assert payload["vehicles"] == original["vehicles"]
    assert payload["policy"] == original["policy"]
    assert payload["verification"]["status"] == "unusable_output"
    assert payload["verification"]["call_count"] == 0
    assert payload["verification"]["usage"]["total_tokens"] == 0


def test_coverage_verification_replaces_only_target_rows_and_checks_vehicle_identity():
    import json

    from policyextract.ontology.normalization import enrich_coverage_from_registry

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

    from policyextract.ontology.normalization import enrich_coverage_from_registry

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


@pytest.mark.parametrize(
    ("finish_reason", "block_reason"),
    [
        ("MAX_TOKENS", None),
        ("SAFETY", None),
        ("OTHER", None),
        (None, "PROHIBITED_CONTENT"),
    ],
)
def test_non_stop_verifier_response_emits_verification_incomplete_review(
    mock_db_session, finish_reason, block_reason
):
    from policyextract.ontology.normalization import enrich_coverage_from_registry
    from policyextract.validation import derive_system_review_from_payload

    other_vin = "1HGCM82633A004353"
    payload = {
        "classification": {
            "policy_type": "commercial_auto",
            "document_type": "declarations_page",
        },
        "policy": {"policy_number": "POL-VER-1", "naic_number": "12345"},
        "vehicles": [{"vin": VALID_VIN}, {"vin": other_vin}],
        "coverages": [
            enrich_coverage_from_registry(
                {"coverage_code": "COMP", "limits": {}, "deductible": 500, "vehicle_vin": VALID_VIN}
            )
        ],
    }
    # Even if the response body looks like valid JSON, non-STOP must be rejected as unusable_output.
    verifier_response = StructuredGenerationResult(
        text='[{"target_id":"target-0","resolution":"UNCHANGED","document_value":null,"page_number":1,"coverage_rows":null}]',
        finish_reason=finish_reason,
        block_reason=block_reason,
    )
    data, _usage, error, _transport = _run_profiled_pipeline(
        mock_db_session,
        assembled=payload,
        profile=COMMERCIAL_AUTO_PROFILE,
        verifier_response=verifier_response,
    )

    assert error is None
    assert data["verification"]["status"] == "unusable_output"
    review = derive_system_review_from_payload(data)
    assert review.disposition == "REVIEW"
    assert "VERIFICATION_INCOMPLETE" in review.reason_codes


def test_verification_target_cap_exceeded_emits_verification_incomplete_and_survives_cache_hit(
    mock_db_session,
):
    import json

    from modules.extraction.pipeline import ExtractionPipeline
    from policyextract.validation import derive_system_review_from_payload

    # 13 invalid VINs exceed MAX_VERIFICATION_TARGETS (12).
    bad_vins = [f"BAD-VIN-{index:02d}" for index in range(MAX_VERIFICATION_TARGETS + 1)]
    fixed_vins = [f"1HGCM82633A{index:06d}" for index in range(MAX_VERIFICATION_TARGETS)]
    payload = {
        "classification": {
            "policy_type": "commercial_auto",
            "document_type": "declarations_page",
        },
        "policy": {"policy_number": "POL-CAP-1", "naic_number": "12345"},
        "vehicles": [{"vin": vin} for vin in bad_vins],
        "coverages": [],
    }
    verifier_rows = [
        {
            "target_id": f"target-{index}",
            "resolution": "CORRECTED",
            "document_value": fixed_vins[index],
            "page_number": 1,
        }
        for index in range(MAX_VERIFICATION_TARGETS)
    ]
    verifier_response = StructuredGenerationResult(
        text=json.dumps(verifier_rows),
        finish_reason="STOP",
    )

    data, _usage, error, _transport = _run_profiled_pipeline(
        mock_db_session,
        assembled=payload,
        profile=COMMERCIAL_AUTO_PROFILE,
        verifier_response=verifier_response,
    )

    assert error is None
    assert data["verification"]["status"] == "corrected"
    assert data["verification"]["corrected_count"] == MAX_VERIFICATION_TARGETS
    assert "target_cap_exceeded" in data["extraction_audit"]["verification_incomplete"]
    assert data["validation"]["summary"]["reason_code_counts"]["VERIFICATION_INCOMPLETE"] == 1
    review = derive_system_review_from_payload(data)
    assert "VERIFICATION_INCOMPLETE" in review.reason_codes

    # Simulate a cache hit on the stored result: VERIFICATION_INCOMPLETE stays present.
    cache = MagicMock()
    cache.get.return_value = deepcopy(data)
    processor = _processor()
    transport = MagicMock()
    transport.last_call_retries.return_value = 0
    transport.retries_for.return_value = 0
    pipeline = ExtractionPipeline(session=mock_db_session, provider=transport)
    with (
        patch("modules.extraction.pipeline.ExtractionCache", return_value=cache),
        patch("modules.extraction.pipeline.PdfProcessor", return_value=processor),
    ):
        hit_data, hit_usage, hit_error = pipeline.run(b"%PDF-cap-cache", force_refresh=False)

    assert hit_error is None
    assert hit_usage["source"] == "cache"
    transport.generate_structured.assert_not_called()
    assert hit_data["validation"]["summary"]["reason_code_counts"]["VERIFICATION_INCOMPLETE"] == 1


def test_personal_auto_is_unaffected_by_verification_incomplete(mock_db_session):
    from policyextract.products.personal_auto.profile import PERSONAL_AUTO_PROFILE

    payload = {
        "classification": {
            "policy_type": "personal_auto",
            "document_type": "declarations_page",
        },
        "policy": {
            "policy_number": "PA-1",
            "carrier_name": "GEICO",
            "insured_name": "Jane Doe",
            "effective_date": "01/01/2026",
            "expiration_date": "07/01/2026",
        },
        "vehicles": [{"vin": "BAD-VIN"}],
        "coverages": [],
    }
    data, _usage, error, transport = _run_profiled_pipeline(
        mock_db_session,
        assembled=payload,
        profile=PERSONAL_AUTO_PROFILE,
    )

    assert error is None
    transport.generate_structured.assert_not_called()
    assert "verification" not in data
    assert "VERIFICATION_INCOMPLETE" not in data["validation"]["summary"]["reason_code_counts"]
