from types import SimpleNamespace

import pytest

from policyextract._util.naic import is_blank_naic, normalize_naic, resolve_naic_number
from utils.naic_utils import get_naic_for_carrier, normalize_policy_naic_fields, resolve_review_naic


def test_normalize_naic_accepts_five_digit_codes():
    assert normalize_naic("12345") == "12345"
    assert normalize_naic(" 01234 ") == "01234"


@pytest.mark.parametrize("value", ["1234", "123456", "abcde", "null", "", None])
def test_normalize_naic_rejects_invalid_or_nullish_values(value):
    assert normalize_naic(value) is None


def test_resolve_naic_prefers_valid_explicit_value():
    assert (
        resolve_naic_number(
            explicit_naic="12345",
            carrier_name="Progressive",
            underwriter_name="United Financial Casualty Co",
        )
        == "12345"
    )


@pytest.mark.parametrize("value", ["123", "1234", "123456", "ABCDE", "BAD", 0, 123])
def test_resolve_naic_never_substitutes_carrier_for_malformed_explicit_naic(value):
    assert (
        resolve_naic_number(
            explicit_naic=value,
            carrier_name="Progressive",
            underwriter_name="United Financial Casualty Co",
        )
        is None
    )
    assert resolve_naic_number(explicit_naic=value, carrier_name="Geico General") is None


@pytest.mark.parametrize("blank_value", [None, "", "   ", "null", "NONE", "N/A", "na", "-"])
def test_resolve_naic_falls_back_to_registry_only_when_explicit_is_blank(blank_value):
    assert is_blank_naic(blank_value) is True
    assert (
        resolve_naic_number(
            explicit_naic=blank_value,
            carrier_name="Progressive",
            underwriter_name="United Financial Casualty Co",
        )
        == "11770"
    )
    assert resolve_naic_number(explicit_naic=blank_value, carrier_name="Geico General") == "35882"


def test_resolve_naic_prefers_underwriter_before_brand_carrier():
    assert (
        resolve_naic_number(
            carrier_name="Progressive",
            underwriter_name="United Financial Casualty Co",
        )
        == "11770"
    )


def test_existing_progressive_and_geico_mappings_resolve():
    assert resolve_naic_number(carrier_name="Progressive") == "24260"
    assert resolve_naic_number(carrier_name="GEICO") == "37923"
    assert get_naic_for_carrier("GEICO Casualty Company") == "41491"


def test_normalize_policy_naic_fields_preserves_valid_explicit_naic():
    policy_data = {
        "carrier_name": "Progressive",
        "underwriter_name": "United Financial Casualty Co",
        "naic_number": "12345",
    }

    normalize_policy_naic_fields(policy_data)

    assert policy_data["naic_number"] == "12345"


def test_normalize_policy_naic_fields_does_not_substitute_registry_for_malformed_explicit():
    policy_data = {
        "carrier_name": "Progressive",
        "underwriter_name": "United Financial Casualty Co",
        "naic_number": "123",
    }

    normalize_policy_naic_fields(policy_data)

    assert policy_data["naic_number"] is None


def test_normalize_policy_naic_fields_resolves_blank_explicit_from_registry():
    policy_data = {
        "carrier_name": "Progressive",
        "underwriter_name": "United Financial Casualty Co",
        "naic_number": "",
    }

    normalize_policy_naic_fields(policy_data)

    assert policy_data["naic_number"] == "11770"


def test_normalize_policy_naic_fields_sets_none_when_invalid_and_unresolved():
    policy_data = {
        "carrier_name": "Unknown Carrier",
        "naic_number": "BAD",
    }

    normalize_policy_naic_fields(policy_data)

    assert policy_data["naic_number"] is None


def test_normalize_policy_naic_fields_re_resolves_existing_policy_insurer_change():
    policy_data = {
        "carrier_name": "Progressive",
        "underwriter_name": "United Financial Casualty Co",
    }
    existing_policy = SimpleNamespace(
        carrier_name="Old Carrier",
        underwriter_name=None,
        naic_number="12345",
    )

    normalize_policy_naic_fields(policy_data, existing_policy)

    assert policy_data["naic_number"] == "11770"


def test_normalize_policy_naic_fields_leaves_unrelated_update_untouched():
    policy_data = {"insured_name": "Updated Test"}
    existing_policy = SimpleNamespace(
        carrier_name="Progressive",
        underwriter_name="United Financial Casualty Co",
        naic_number="12345",
    )

    normalize_policy_naic_fields(policy_data, existing_policy)

    assert "naic_number" not in policy_data


def test_resolve_review_naic_prefers_valid_explicit_value():
    value, warning = resolve_review_naic(
        {
            "carrier_name": "Progressive",
            "underwriter_name": "United Financial Casualty Co",
            "naic_number": "12345",
        }
    )

    assert value == "12345"
    assert warning is None


def test_resolve_review_naic_flags_invalid_explicit_without_registry_substitution():
    value, warning = resolve_review_naic(
        {
            "carrier_name": "Progressive",
            "underwriter_name": "United Financial Casualty Co",
            "naic_number": "123",
        }
    )

    assert value == ""
    assert warning == "Invalid NAIC format. Enter a 5-digit NAIC code before issuing a COI."


def test_resolve_review_naic_fills_blank_naic_from_registry():
    value, warning = resolve_review_naic(
        {
            "carrier_name": "Progressive",
            "underwriter_name": "United Financial Casualty Co",
            "naic_number": "",
        }
    )

    assert value == "11770"
    assert warning is None


def test_resolve_review_naic_warns_when_missing_and_unresolved():
    value, warning = resolve_review_naic(
        {
            "carrier_name": "Unknown Carrier",
            "underwriter_name": None,
            "naic_number": None,
        }
    )

    assert value == ""
    assert warning == "Missing NAIC. Enter a 5-digit NAIC code before issuing a COI."


@pytest.mark.parametrize(
    "generic_name",
    [
        "GEICO General Insurance Company / United Financial Casualty Company",
        "Insurance Company",
        "Ins Co",
        "Mutual",
        "Mutual Insurance Company",
        "American",
        "National",
        "United",
        "General",
        "Casualty",
        "Indemnity",
        "Progressive Unknown Subsidiary Ins Co",
        "GEICO Marine Insurance Company",
    ],
)
def test_generic_or_ambiguous_carrier_names_never_guess_naic(generic_name):
    assert get_naic_for_carrier(generic_name) == ""
    assert resolve_naic_number(carrier_name=generic_name) is None


def test_ambiguous_underwriters_do_not_fall_back_to_the_brand():
    assert (
        resolve_naic_number(
            carrier_name="GEICO",
            underwriter_name="GEICO General Insurance Company / GEICO Indemnity Company",
        )
        is None
    )


def test_review_suggests_missing_naic_once_and_honors_an_explicit_clear():
    from core.application.extraction_review import apply_policy_overrides
    from core.application.policy_factory import prepare_extraction_candidate

    source = {"policy": {"carrier_name": "GEICO General Insurance Company", "naic_number": None}}
    untouched = apply_policy_overrides(source, {})
    assert untouched["policy"]["naic_number"] == "35882"
    assert prepare_extraction_candidate(untouched)["policy"]["naic_number"] == "35882"
    cleared = apply_policy_overrides(source, {"naic_number": ""})
    assert prepare_extraction_candidate(cleared)["policy"]["naic_number"] is None
    assert source["policy"]["naic_number"] is None


def test_dotted_initialism_carrier_name_still_resolves():
    assert get_naic_for_carrier("G.E.I.C.O.") == "37923"
    assert resolve_naic_number(carrier_name="G.E.I.C.O.") == "37923"


def test_apply_policy_overrides_populates_naic_alias_when_operator_enters_value():
    from core.application.extraction_review import apply_policy_overrides

    source = {"policy": {"carrier_name": "Unknown Carrier", "naic_number": None}}
    edited = apply_policy_overrides(source, {"naic_number": "12345"})
    assert edited["policy"]["naic_number"] == "12345"
    assert edited["policy"]["naic"] == "12345"
