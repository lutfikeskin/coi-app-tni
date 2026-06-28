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
