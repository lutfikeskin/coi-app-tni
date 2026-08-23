from unittest.mock import MagicMock

from modules.extraction.extraction_invoke import invoke_extraction


def test_invoke_coi_summary_request_type():
    transport = MagicMock()
    transport.call_gemini.return_value = MagicMock(text="{}", usage_metadata=None)

    invoke_extraction(
        "coi_summary",
        transport=transport,
        active_cache=None,
        uploaded_file=MagicMock(),
        user_policy_type=None,
        scoped_policy_type=None,
        carrier_hint_block="hint",
        correlation_id="c1",
    )

    assert transport.call_gemini.call_args.kwargs["request_type"] == "coi_summary"


def test_invoke_endorsement_summary_request_type():
    transport = MagicMock()
    transport.call_gemini.return_value = MagicMock(text="{}", usage_metadata=None)

    invoke_extraction(
        "endorsement_summary",
        transport=transport,
        active_cache=None,
        uploaded_file=MagicMock(),
        user_policy_type=None,
        scoped_policy_type=None,
        carrier_hint_block="",
        correlation_id="c2",
    )

    assert (
        transport.call_gemini.call_args.kwargs["request_type"] == "endorsement_summary"
    )


def test_unknown_goal_falls_back_to_full_policy_dispatch():
    transport = MagicMock()
    transport.call_gemini.return_value = MagicMock(text="{}", usage_metadata=None)

    invoke_extraction(
        "not_a_real_goal",
        transport=transport,
        active_cache=None,
        uploaded_file=MagicMock(),
        user_policy_type=None,
        scoped_policy_type="personal_auto",
        carrier_hint_block="",
        registry_json="{}",
        correlation_id="c3",
    )

    assert transport.call_gemini.call_args.kwargs["request_type"] == "universal_one_shot"


def test_invoke_uses_passed_commercial_auto_profile_without_changing_request_contract():
    from google.genai import types

    from modules.extraction.extraction_contract import EXTRACTION_MODEL, THINKING_BUDGET
    from modules.extraction.product_profiles import COMMERCIAL_AUTO_PROFILE
    from modules.extraction.prompts import get_extract_all_prompt

    transport = MagicMock()
    transport.call_gemini.return_value = MagicMock(text="{}", usage_metadata=None)
    uploaded = MagicMock()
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

    kwargs = transport.call_gemini.call_args.kwargs
    assert kwargs["model"] == EXTRACTION_MODEL
    assert kwargs["request_type"] == "universal_one_shot"
    assert kwargs["correlation_id"] == "c4"
    assert kwargs["contents"][0] is uploaded
    expected_prompt = get_extract_all_prompt(
        registry,
        user_policy_type=None,
        scoped_policy_type="commercial_auto",
        carrier_hints_suffix="",
        unreliable_fields=None,
    )
    assert kwargs["contents"][1] == expected_prompt
    assert kwargs["contents"][1] == COMMERCIAL_AUTO_PROFILE.build_prompt(
        "full_policy",
        user_policy_type=None,
        scoped_policy_type="commercial_auto",
        carrier_hint_block="",
        registry_json=registry,
        unreliable_fields=None,
    )
    config = kwargs["config"]
    assert config.response_mime_type == "application/json"
    assert config.response_schema == COMMERCIAL_AUTO_PROFILE.response_schema("full_policy")
    assert isinstance(config.thinking_config, types.ThinkingConfig)
    assert config.thinking_config.thinking_budget == THINKING_BUDGET
