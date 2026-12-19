from policyextract._util.policy_number import (
    normalize_policy_number_for_master_key,
    normalize_policy_number_for_matching,
)


def test_matching_strips_spaces_and_hyphens():
    assert normalize_policy_number_for_matching(" ab-123 ") == "AB123"


def test_matching_strips_punctuation_for_consistency_with_master_key():
    assert normalize_policy_number_for_matching("AB.123") == "AB123"


def test_master_key_strips_all_non_alphanumeric():
    assert normalize_policy_number_for_master_key("AB.123") == "AB123"
    assert normalize_policy_number_for_master_key(" ab-123 ") == "AB123"


def test_matching_returns_none_for_empty():
    assert normalize_policy_number_for_matching("") is None
    assert normalize_policy_number_for_matching(None) is None
