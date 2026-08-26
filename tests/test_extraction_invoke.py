from unittest.mock import MagicMock

from modules.extraction.extraction_invoke import invoke_extraction
from modules.extraction.provider import (
    OpaqueDocumentReference,
    StructuredGenerationResult,
)


def test_invoke_coi_summary_request_type():
    transport = MagicMock()
    transport.generate_structured.return_value = StructuredGenerationResult(text="{}")

    invoke_extraction(
        "coi_summary",
        transport=transport,
        active_cache=None,
        uploaded_file=OpaqueDocumentReference("document-1"),
        user_policy_type=None,
        scoped_policy_type=None,
        carrier_hint_block="hint",
        correlation_id="c1",
    )

    request = transport.generate_structured.call_args.args[0]
    assert request.request_type == "coi_summary"
    assert request.correlation_id == "c1"
    assert request.document == OpaqueDocumentReference("document-1")
    assert request.cache is None


def test_invoke_endorsement_summary_request_type():
    transport = MagicMock()
    transport.generate_structured.return_value = StructuredGenerationResult(text="{}")

    invoke_extraction(
        "endorsement_summary",
        transport=transport,
        active_cache=None,
        uploaded_file=OpaqueDocumentReference("document-2"),
        user_policy_type=None,
        scoped_policy_type=None,
        carrier_hint_block="",
        correlation_id="c2",
    )

    request = transport.generate_structured.call_args.args[0]
    assert request.request_type == "endorsement_summary"


def test_unknown_goal_falls_back_to_full_policy_dispatch():
    transport = MagicMock()
    transport.generate_structured.return_value = StructuredGenerationResult(text="{}")

    invoke_extraction(
        "not_a_real_goal",
        transport=transport,
        active_cache=None,
        uploaded_file=OpaqueDocumentReference("document-3"),
        user_policy_type=None,
        scoped_policy_type="personal_auto",
        carrier_hint_block="",
        registry_json="{}",
        correlation_id="c3",
    )

    request = transport.generate_structured.call_args.args[0]
    assert request.request_type == "universal_one_shot"


def test_invoke_uses_passed_commercial_auto_profile_without_provider_types():
    from modules.extraction.extraction_contract import EXTRACTION_MODEL, THINKING_BUDGET
    from modules.extraction.product_profiles import COMMERCIAL_AUTO_PROFILE
    from modules.extraction.prompts import get_extract_all_prompt

    transport = MagicMock()
    transport.generate_structured.return_value = StructuredGenerationResult(text="{}")
    uploaded = OpaqueDocumentReference("document-4")
    registry = COMMERCIAL_AUTO_PROFILE.compact_registry_json()

    invoke_extraction(
        "full_policy",
        transport=transport,
        active_cache=None,
        uploaded_file=uploaded,
        user_policy_type=None,
        scoped_policy_type="commercial_auto",
        carrier_hint_block="",
        registry_json=registry,
        unreliable_fields=None,
        correlation_id="c4",
        profile=COMMERCIAL_AUTO_PROFILE,
    )

    request = transport.generate_structured.call_args.args[0]
    assert request.model == EXTRACTION_MODEL
    assert request.request_type == "universal_one_shot"
    assert request.correlation_id == "c4"
    assert request.document is uploaded
    assert request.cache is None
    expected_prompt = get_extract_all_prompt(
        registry,
        user_policy_type=None,
        scoped_policy_type="commercial_auto",
        carrier_hints_suffix="",
        unreliable_fields=None,
    )
    assert request.prompt == expected_prompt
    assert request.prompt == COMMERCIAL_AUTO_PROFILE.build_prompt(
        "full_policy",
        user_policy_type=None,
        scoped_policy_type="commercial_auto",
        carrier_hint_block="",
        registry_json=registry,
        unreliable_fields=None,
    )
    assert request.response_schema["type"] == "OBJECT"
    assert request.response_schema["properties"]["policy"]["type"] == "OBJECT"
    assert request.thinking_budget == THINKING_BUDGET
