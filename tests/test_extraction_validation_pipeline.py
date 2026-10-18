"""Pipeline seam tests for M9 validation metadata and run persistence."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from core.database import ExtractionRun
from modules.extraction.document_routing import RoutingDecision
from modules.extraction.pipeline import ExtractionPipeline
from modules.extraction.products.commercial_auto.profile import COMMERCIAL_AUTO_PROFILE
from modules.extraction.provider import OpaqueDocumentReference, StructuredGenerationResult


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


def _non_extractable_decision():
    return RoutingDecision(
        classification={
            "document_type": "quote",
            "policy_type": "commercial_auto",
            "confidence": "high",
        },
        scoped_policy_type="commercial_auto",
        extraction_goal=None,
        extractable=False,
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
        patch("modules.extraction.pipeline.resolve_routing", return_value=_decision()),
        patch("modules.extraction.pipeline.routing_needs_llm_classifier", return_value=False),
        patch(
            "modules.extraction.pipeline.get_product_profile", return_value=COMMERCIAL_AUTO_PROFILE
        ),
        patch("modules.extraction.pipeline.get_cached_registry_json", return_value="{}"),
        patch(
            "modules.extraction.pipeline.build_carrier_context",
            return_value=SimpleNamespace(carrier_hint_block="", unreliable_fields=[]),
        ),
        patch(
            "modules.extraction.pipeline.invoke_extraction",
            return_value=StructuredGenerationResult(text="{}"),
        ),
        patch(
            "modules.extraction.pipeline.parse_json_response",
            return_value={"policy": {}},
        ),
        patch("modules.extraction.pipeline.apply_parsed_extraction", return_value=None),
        patch(
            "modules.extraction.pipeline.assemble_extraction_result",
            return_value={
                "classification": assembled_classification or _decision().classification,
                "policy": {},
                "coverages": [],
                "vehicles": [],
                "extraction_audit": {},
            },
        ),
        patch("modules.extraction.pipeline.collect_coverage_text_signals", return_value=[]),
        patch("modules.extraction.pipeline.audit_coverage_signal_gaps", return_value=[]),
        patch("modules.extraction.pipeline.build_field_evidence", return_value={}),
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
    assert data["validation"]["summary"]["reason_code_counts"] == {"MISSING_POLICY_NUMBER": 1}
    assert data["validation"]["findings"][0]["field_path"] == "policy.policy_number"
    assert data["validation"]["findings"][0]["entity_key"] == "policy[0]"
    saved = mock_db_session.get(ExtractionRun, data["_extraction_run_id"])
    assert saved.quality_flags_json["validation"] == data["validation"]["summary"]
    validation_steps = [
        step for step in saved.steps_json if step["name"] == "deterministic_validation"
    ]
    assert validation_steps == [
        {"name": "deterministic_validation", "status": "success", "metadata": {"count": 1}}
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
    assert data["validation"]["summary"]["reason_code_counts"] == {"MISSING_POLICY_NUMBER": 1}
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
            "modules.extraction.pipeline.get_product_profile", return_value=COMMERCIAL_AUTO_PROFILE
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
            "modules.extraction.pipeline.get_product_profile", return_value=COMMERCIAL_AUTO_PROFILE
        ),
    ):
        data, usage, error = pipeline.run(b"%PDF-validation", force_refresh=False)

    assert error is None
    assert usage["source"] == "cache"
    assert data["validation"]["summary"]["total_count"] == 1
    transport.generate_structured.assert_not_called()
    transport.upload_document.assert_not_called()
    saved = mock_db_session.get(ExtractionRun, data["_extraction_run_id"])
    assert saved.quality_flags_json["validation"] == data["validation"]["summary"]
    assert saved.resolved_policy_type == "commercial_auto"
    assert saved.document_type == "declarations_page"


def test_non_extractable_result_is_cached_and_reused_without_validation_or_provider(
    mock_db_session,
):
    cache = MagicMock()
    cache.get.return_value = None
    processor = _processor()
    transport = _transport()
    pipeline = ExtractionPipeline(session=mock_db_session, provider=transport)
    profile = MagicMock()

    patches = [
        patch("modules.extraction.pipeline.ExtractionCache", return_value=cache),
        patch("modules.extraction.pipeline.PdfProcessor", return_value=processor),
        patch(
            "modules.extraction.pipeline.resolve_routing",
            return_value=_non_extractable_decision(),
        ),
        patch("modules.extraction.pipeline.routing_needs_llm_classifier", return_value=False),
        patch("modules.extraction.pipeline.get_product_profile", return_value=profile),
    ]
    for context in patches:
        context.__enter__()
    try:
        first_data, _first_usage, first_error = pipeline.run(b"%PDF-non-extractable")
        cached_payload = dict(cache.save.call_args.args[1])
        cache.get.return_value = cached_payload
        second_data, second_usage, second_error = pipeline.run(b"%PDF-non-extractable")
    finally:
        for context in reversed(patches):
            context.__exit__(None, None, None)

    assert first_error is None
    assert second_error is None
    assert first_data["extractable"] is False
    assert second_data["extractable"] is False
    assert second_data["document_type"] == first_data["document_type"] == "quote"
    assert second_data["message"] == first_data["message"]
    assert second_usage["source"] == "cache"
    assert transport.upload_document.call_count == 1
    assert transport.delete_document.call_count == 1
    transport.generate_structured.assert_not_called()
    profile.validate_result.assert_not_called()
    assert cache.save.call_count == 1


def test_force_refresh_bypasses_non_extractable_result_cache(mock_db_session):
    cache = MagicMock()
    cache.get.return_value = {
        "document_type": "quote",
        "extractable": False,
        "message": "cached quote",
        "classification": _non_extractable_decision().classification,
    }
    processor = _processor()
    transport = _transport()
    pipeline = ExtractionPipeline(session=mock_db_session, provider=transport)

    with (
        patch("modules.extraction.pipeline.ExtractionCache", return_value=cache),
        patch("modules.extraction.pipeline.PdfProcessor", return_value=processor),
        patch(
            "modules.extraction.pipeline.resolve_routing",
            return_value=_non_extractable_decision(),
        ) as resolve_routing,
        patch("modules.extraction.pipeline.routing_needs_llm_classifier", return_value=False),
    ):
        data, usage, error = pipeline.run(b"%PDF-non-extractable", force_refresh=True)

    assert error is None
    assert usage.get("source") != "cache"
    assert data["extractable"] is False
    assert resolve_routing.call_count == 1
    assert transport.upload_document.call_count == 1
    transport.generate_structured.assert_not_called()
    assert cache.save.call_count == 1
