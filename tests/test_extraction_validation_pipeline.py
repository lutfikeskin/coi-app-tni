"""Pipeline seam tests for M9 validation metadata and run persistence."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from core.database import ExtractionRun
from modules.extraction.pipeline import ExtractionPipeline
from policyextract.pipeline.cache_version import product_module_identity
from policyextract.products.commercial_auto.profile import COMMERCIAL_AUTO_PROFILE
from policyextract.providers.base import OpaqueDocumentReference, StructuredGenerationResult
from policyextract.routing import RoutingDecision


def _processor():
    processor = MagicMock()
    processor.get_hash.return_value = "validation-pipeline-hash"
    processor.get_page_count.return_value = 1
    processor.early_page_text_lower.return_value = "carrier declarations page"
    processor.early_page_text.return_value = "carrier declarations page"
    return processor


def _decision():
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


def _transport():
    transport = MagicMock()
    transport.upload_document.return_value = OpaqueDocumentReference("document-ref")
    transport.last_call_retries.return_value = 0
    transport.retries_for.return_value = 0
    return transport


def _common_patches(cache, processor, transport, *, assembled_classification=None):
    return [
        patch("modules.extraction.pipeline.ExtractionCache", return_value=cache),
        patch("modules.extraction.pipeline.PdfProcessor", return_value=processor),
        patch("policyextract.pipeline.runner.resolve_routing", return_value=_decision()),
        patch("policyextract.pipeline.runner.routing_needs_llm_classifier", return_value=False),
        patch(
            "policyextract.pipeline.runner.get_product_profile",
            return_value=COMMERCIAL_AUTO_PROFILE,
        ),
        patch("policyextract.pipeline.runner.get_cached_registry_json", return_value="{}"),
        patch(
            "policyextract.pipeline.runner.build_carrier_context",
            return_value=SimpleNamespace(carrier_hint_block="", unreliable_fields=[]),
        ),
        patch(
            "policyextract.pipeline.runner.invoke_extraction",
            return_value=StructuredGenerationResult(text="{}"),
        ),
        patch(
            "policyextract.pipeline.runner.parse_json_response",
            return_value={"policy": {}},
        ),
        patch("policyextract.pipeline.runner.apply_parsed_extraction", return_value=None),
        patch(
            "policyextract.pipeline.runner.assemble_extraction_result",
            return_value={
                "classification": assembled_classification or _decision().classification,
                "policy": {},
                "coverages": [],
                "vehicles": [],
                "extraction_audit": {},
            },
        ),
        patch("policyextract.pipeline.runner.collect_coverage_text_signals", return_value=[]),
        patch("policyextract.pipeline.runner.audit_coverage_signal_gaps", return_value=[]),
        patch("policyextract.pipeline.runner.build_field_evidence", return_value={}),
    ]


def test_fresh_commercial_auto_run_attaches_validation_and_safe_run_summary(mock_db_session):
    cache = MagicMock()
    cache.get.return_value = None
    processor = _processor()
    transport = _transport()
    pipeline = ExtractionPipeline(session=mock_db_session, provider=transport)

    patches = _common_patches(cache, processor, transport)
    for context in patches:
        context.__enter__()
    try:
        data, _usage, error = pipeline.run(b"%PDF-validation", force_refresh=True)
    finally:
        for context in reversed(patches):
            context.__exit__(None, None, None)

    assert error is None
    assert data["validation"]["summary"]["reason_code_counts"] == {
        "EMPTY_COVERAGES": 1,
        "MISSING_CARRIER_NAME": 1,
        "MISSING_EFFECTIVE_DATE": 1,
        "MISSING_EXPIRATION_DATE": 1,
        "MISSING_INSURED_NAME": 1,
        "MISSING_POLICY_NUMBER": 1,
    }
    assert data["validation"]["findings"][0]["field_path"] == "policy.policy_number"
    assert data["validation"]["findings"][0]["entity_key"] == "policy[0]"
    saved = mock_db_session.get(ExtractionRun, data["_extraction_run_id"])
    assert saved.quality_flags_json["validation"] == data["validation"]["summary"]
    validation_steps = [
        step for step in saved.steps_json if step["name"] == "deterministic_validation"
    ]
    assert validation_steps == [
        {"name": "deterministic_validation", "status": "success", "metadata": {"count": 6}}
    ]
    # The extraction invocation itself is mocked; validation never reaches the provider.
    transport.generate_structured.assert_not_called()


def test_fresh_result_uses_routed_commercial_auto_validator_when_result_classifies_personal_auto(
    mock_db_session,
):
    cache = MagicMock()
    cache.get.return_value = None
    processor = _processor()
    transport = _transport()
    pipeline = ExtractionPipeline(session=mock_db_session, provider=transport)

    patches = _common_patches(
        cache,
        processor,
        transport,
        assembled_classification={
            "document_type": "declarations_page",
            "policy_type": "personal_auto",
        },
    )
    for context in patches:
        context.__enter__()
    try:
        data, _usage, error = pipeline.run(b"%PDF-validation", force_refresh=True)
    finally:
        for context in reversed(patches):
            context.__exit__(None, None, None)

    assert error is None
    assert data["validation"]["summary"]["reason_code_counts"] == {
        "EMPTY_COVERAGES": 1,
        "MISSING_CARRIER_NAME": 1,
        "MISSING_EFFECTIVE_DATE": 1,
        "MISSING_EXPIRATION_DATE": 1,
        "MISSING_INSURED_NAME": 1,
        "MISSING_POLICY_NUMBER": 1,
    }
    assert data["classification"]["policy_type"] == "personal_auto"
    transport.generate_structured.assert_not_called()


def test_cached_user_selection_keeps_commercial_auto_effective_and_records_model_disagreement(
    mock_db_session,
):
    cached = {
        "classification": {
            "document_type": "declarations_page",
            "policy_type": "personal_auto",
            "confidence": "high",
        },
        "policy": {},
        "coverages": [],
        "vehicles": [],
        "extraction_audit": {},
        # A cached result carries the identity of the product module that wrote it
        # (Milestone 3d); without it the runner treats the entry as a miss.
        "product_module": product_module_identity("commercial_auto"),
    }
    cache = MagicMock()
    cache.get.return_value = cached
    processor = _processor()
    transport = _transport()
    pipeline = ExtractionPipeline(session=mock_db_session, provider=transport)

    with (
        patch("modules.extraction.pipeline.ExtractionCache", return_value=cache),
        patch("modules.extraction.pipeline.PdfProcessor", return_value=processor),
        patch(
            "policyextract.pipeline.runner.get_product_profile",
            return_value=COMMERCIAL_AUTO_PROFILE,
        ),
    ):
        data, usage, error = pipeline.run(
            b"%PDF-validation",
            force_refresh=False,
            user_policy_type="commercial_auto",
        )

    assert error is None
    assert usage["source"] == "cache"
    assert data["classification"]["policy_type"] == "commercial_auto"
    assert data["classification"]["model_policy_type"] == "personal_auto"
    assert data["validation"]["summary"]["reason_code_counts"] == {
        "EMPTY_COVERAGES": 1,
        "MISSING_CARRIER_NAME": 1,
        "MISSING_EFFECTIVE_DATE": 1,
        "MISSING_EXPIRATION_DATE": 1,
        "MISSING_INSURED_NAME": 1,
        "MISSING_POLICY_NUMBER": 1,
        "PRODUCT_MISMATCH": 1,
    }
    assert data["extraction_audit"]["classification_warnings"]
    transport.generate_structured.assert_not_called()
    transport.upload_document.assert_not_called()
    saved = mock_db_session.get(ExtractionRun, data["_extraction_run_id"])
    assert saved.resolved_policy_type == "commercial_auto"


def test_cached_commercial_auto_run_revalidates_without_provider_and_persists_summary(
    mock_db_session,
):
    cached = {
        "classification": {
            "document_type": "declarations_page",
            "policy_type": "commercial_auto",
            "confidence": "high",
        },
        "policy": {},
        "coverages": [],
        "vehicles": [],
        "extraction_audit": {},
        # A cached result carries the identity of the product module that wrote it
        # (Milestone 3d); without it the runner treats the entry as a miss.
        "product_module": product_module_identity("commercial_auto"),
    }
    cache = MagicMock()
    cache.get.return_value = cached
    processor = _processor()
    transport = _transport()
    pipeline = ExtractionPipeline(session=mock_db_session, provider=transport)

    with (
        patch("modules.extraction.pipeline.ExtractionCache", return_value=cache),
        patch("modules.extraction.pipeline.PdfProcessor", return_value=processor),
        patch(
            "policyextract.pipeline.runner.get_product_profile",
            return_value=COMMERCIAL_AUTO_PROFILE,
        ),
    ):
        data, usage, error = pipeline.run(b"%PDF-validation", force_refresh=False)

    assert error is None
    assert usage["source"] == "cache"
    assert data["validation"]["summary"]["total_count"] == 6
    transport.generate_structured.assert_not_called()
    transport.upload_document.assert_not_called()
    saved = mock_db_session.get(ExtractionRun, data["_extraction_run_id"])
    assert saved.quality_flags_json["validation"] == data["validation"]["summary"]
    assert saved.resolved_policy_type == "commercial_auto"
    assert saved.document_type == "declarations_page"
