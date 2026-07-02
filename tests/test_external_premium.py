from core.database import Policy
from core.external_premium import is_premium_mismatch, premium_values_differ
from core.premium_metadata import PREMIUM_SOURCE_BITRIX, PREMIUM_SOURCE_EXTRACTION


def test_premium_values_differ_normalizes_currency_symbols():
    assert premium_values_differ("$500.00", "500") is False
    assert premium_values_differ("$500.00", "$999.00") is True


def test_is_premium_mismatch_only_for_protected_sources():
    policy = Policy(
        policy_number="M-1",
        premium="$500.00",
        premium_source=PREMIUM_SOURCE_EXTRACTION,
        bitrix_premium="$999.00",
    )
    assert is_premium_mismatch(policy) is True

    bitrix_policy = Policy(
        policy_number="M-2",
        premium="$500.00",
        premium_source=PREMIUM_SOURCE_BITRIX,
        bitrix_premium="$999.00",
    )
    assert is_premium_mismatch(bitrix_policy) is False

    aligned = Policy(
        policy_number="M-3",
        premium="$500.00",
        premium_source=PREMIUM_SOURCE_EXTRACTION,
        bitrix_premium="$500.00",
    )
    assert is_premium_mismatch(aligned) is False
