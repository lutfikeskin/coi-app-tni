"""The routing classifier's provider call counts toward the run's usage."""

from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from core.application.usage_service import UsageService
from core.database import ExtractionRun
from modules.extraction.pipeline import ExtractionPipeline
from policyextract.contract import ROUTING_MODEL
from policyextract.products.commercial_auto.profile import COMMERCIAL_AUTO_PROFILE
from policyextract.providers.base import (
    OpaqueDocumentReference,
    StructuredGenerationResult,
    TokenUsage,
)
from policyextract.routing import RoutingDecision

CLASSIFIER_USAGE = TokenUsage(
    input_tokens=1_000, cached_input_tokens=200, output_tokens=50, total_tokens=1_050
)
EXTRACTION_USAGE = TokenUsage(
    input_tokens=10_000, cached_input_tokens=0, output_tokens=2_000, total_tokens=12_000
)
CLASSIFICATION = {
    "document_type": "declarations_page",
    "policy_type": "commercial_auto",
    "confidence": "high",
}


def _transport():
    transport = MagicMock()
    transport.upload_document.return_value = OpaqueDocumentReference("document-ref")
    transport.last_call_retries.return_value = 0
    transport.retries_for.return_value = 0
    transport.generate_structured.return_value = StructuredGenerationResult(
        text=(
            '{"document_type": "declarations_page", "policy_type": "commercial_auto",'
            ' "confidence": "high"}'
        ),
        usage=CLASSIFIER_USAGE,
        model=ROUTING_MODEL,
    )
    return transport


def _route_with_classifier(*, classify_fn, **_kwargs):
    classification = classify_fn()
    assert classification["document_type"] == "declarations_page"
    return RoutingDecision(
        classification=CLASSIFICATION,
        scoped_policy_type="commercial_auto",
        extraction_goal="full_policy",
        extractable=True,
        skip_reason="llm_classifier",
    )


def _run(pipeline, *, classifier_needed):
    cache = MagicMock()
    cache.get.return_value = None
    processor = MagicMock()
    processor.get_hash.return_value = "classifier-usage-hash"
    processor.get_page_count.return_value = 1
    processor.early_page_text_lower.return_value = "synthetic declarations page"
    processor.early_page_text.return_value = "synthetic declarations page"
    routing = (
        {"side_effect": _route_with_classifier}
        if classifier_needed
        else {"return_value": _route_with_classifier(classify_fn=lambda: CLASSIFICATION)}
    )
    targets = {
        "ExtractionCache": {"return_value": cache},
        "PdfProcessor": {"return_value": processor},
        "routing_needs_llm_classifier": {"return_value": classifier_needed},
        "resolve_routing": routing,
        "get_product_profile": {"return_value": COMMERCIAL_AUTO_PROFILE},
        "build_carrier_context": {
            "return_value": SimpleNamespace(carrier_hint_block="", unreliable_fields=[])
        },
        "invoke_extraction": {
            "return_value": StructuredGenerationResult(
                text="{}", usage=EXTRACTION_USAGE, model=ROUTING_MODEL
            )
        },
        "parse_json_response": {"return_value": {"policy": {}}},
        "apply_parsed_extraction": {"return_value": None},
        "assemble_extraction_result": {
            "return_value": {
                "classification": CLASSIFICATION,
                "policy": {},
                "coverages": [],
                "vehicles": [],
                "extraction_audit": {},
            }
        },
        "collect_coverage_text_signals": {"return_value": []},
        "audit_coverage_signal_gaps": {"return_value": []},
        "build_field_evidence": {"return_value": {}},
    }
    with ExitStack() as stack:
        for name, kwargs in targets.items():
            # The adapter builds the reader and the cache; the runner calls the rest.
            module = (
                "modules.extraction.pipeline"
                if name in {"ExtractionCache", "PdfProcessor"}
                else "policyextract.pipeline.runner"
            )
            stack.enter_context(patch(f"{module}.{name}", **kwargs))
        return pipeline.run(b"%PDF-classifier-usage", force_refresh=True)


@pytest.mark.parametrize("classifier_needed", [True, False])
def test_run_usage_includes_the_classifier_call(mock_db_session, classifier_needed):
    transport = _transport()
    pipeline = ExtractionPipeline(session=mock_db_session, provider=transport)

    data, usage, error = _run(pipeline, classifier_needed=classifier_needed)

    assert error is None
    calls = [CLASSIFIER_USAGE, EXTRACTION_USAGE] if classifier_needed else [EXTRACTION_USAGE]
    assert transport.generate_structured.call_count == (1 if classifier_needed else 0)
    price = UsageService.PRICING[ROUTING_MODEL]
    expected_cost = sum(
        (call.input_tokens - call.cached_input_tokens) * price["input"]
        + call.cached_input_tokens * price["cached_input"]
        + call.output_tokens * price["output"]
        for call in calls
    )
    assert usage["prompt_tokens"] == sum(call.input_tokens for call in calls)
    assert usage["cached_content_tokens"] == sum(call.cached_input_tokens for call in calls)
    assert usage["output_tokens"] == sum(call.output_tokens for call in calls)
    assert usage["total_tokens"] == sum(call.total_tokens for call in calls)
    assert usage["cost"] == pytest.approx(expected_cost)

    saved = mock_db_session.get(ExtractionRun, data["_extraction_run_id"])
    assert saved.input_tokens == usage["prompt_tokens"]
    assert saved.output_tokens == usage["output_tokens"]
    assert saved.total_tokens == usage["total_tokens"]
    assert saved.cost == pytest.approx(expected_cost)


def test_thoughts_tokens_are_billed_and_recorded_on_extraction_run(mock_db_session):
    transport = _transport()
    pipeline = ExtractionPipeline(session=mock_db_session, provider=transport)
    cache = MagicMock()
    cache.get.return_value = None
    processor = MagicMock()
    processor.get_hash.return_value = "thoughts-usage-hash"
    processor.get_page_count.return_value = 1
    processor.early_page_text_lower.return_value = "synthetic declarations page"
    processor.early_page_text.return_value = "synthetic declarations page"

    thinking_usage = TokenUsage(
        input_tokens=1_000,
        cached_input_tokens=100,
        output_tokens=200,
        total_tokens=1_800,
        thoughts_tokens=600,
    )
    with (
        patch("modules.extraction.pipeline.ExtractionCache", return_value=cache),
        patch("modules.extraction.pipeline.PdfProcessor", return_value=processor),
        patch("policyextract.pipeline.runner.routing_needs_llm_classifier", return_value=False),
        patch(
            "policyextract.pipeline.runner.resolve_routing",
            return_value=_route_with_classifier(classify_fn=lambda: CLASSIFICATION),
        ),
        patch(
            "policyextract.pipeline.runner.get_product_profile",
            return_value=COMMERCIAL_AUTO_PROFILE,
        ),
        patch(
            "policyextract.pipeline.runner.build_carrier_context",
            return_value=SimpleNamespace(carrier_hint_block="", unreliable_fields=[]),
        ),
        patch(
            "policyextract.pipeline.runner.invoke_extraction",
            return_value=StructuredGenerationResult(
                text="{}",
                usage=thinking_usage,
                model=ROUTING_MODEL,
                model_version="gemini-3.1-flash-lite-001",
            ),
        ),
        patch("policyextract.pipeline.runner.parse_json_response", return_value={"policy": {}}),
        patch("policyextract.pipeline.runner.apply_parsed_extraction", return_value=None),
        patch(
            "policyextract.pipeline.runner.assemble_extraction_result",
            return_value={
                "classification": CLASSIFICATION,
                "policy": {},
                "coverages": [],
                "vehicles": [],
                "extraction_audit": {},
            },
        ),
        patch("policyextract.pipeline.runner.collect_coverage_text_signals", return_value=[]),
        patch("policyextract.pipeline.runner.audit_coverage_signal_gaps", return_value=[]),
        patch("policyextract.pipeline.runner.build_field_evidence", return_value={}),
    ):
        data, usage, error = pipeline.run(b"%PDF-thoughts", force_refresh=True)

    assert error is None
    price = UsageService.PRICING[ROUTING_MODEL]
    expected_cost = (
        900 * price["input"] + 100 * price["cached_input"] + (200 + 600) * price["output"]
    )
    assert usage["output_tokens"] == 200
    assert usage["thoughts_tokens"] == 600
    assert usage["cost"] == pytest.approx(expected_cost)
    saved = mock_db_session.get(ExtractionRun, data["_extraction_run_id"])
    assert saved.output_tokens == 800
    assert saved.cost == pytest.approx(expected_cost)
    assert saved.quality_flags_json["run_identity"]["model_version"] == "gemini-3.1-flash-lite-001"
