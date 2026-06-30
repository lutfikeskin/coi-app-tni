from __future__ import annotations

from integrations.bitrix.premium_import import BitrixPremiumMatch, BitrixPremiumRecord


def test_bitrix_premium_view_rows_and_filters():
    from views.bitrix_premiums_support import filter_matches, match_rows

    matches = [_match("auto_match", True), _match("no_match", False)]

    filtered = filter_matches(matches, status="auto_match", changed_only=True)
    rows = match_rows(filtered)

    assert len(rows) == 1
    assert rows[0]["Status"] == "auto_match"
    assert rows[0]["Local Policy #"] == "P-1"
    assert rows[0]["Bitrix Premium"] == "$100.00"
    assert rows[0]["Changed"] == "Yes"


def test_bitrix_premium_view_importable_matches_are_exact_changed_premiums():
    from views.bitrix_premiums_support import importable_matches

    matches = [
        _match("auto_match", True),
        _match("auto_match", False),
        _match("needs_review", True),
        _match("no_match", True),
    ]

    importable = importable_matches(matches)

    assert len(importable) == 1
    assert importable[0].status == "auto_match"
    assert importable[0].premium_changed is True


def _match(status: str, changed: bool) -> BitrixPremiumMatch:
    return BitrixPremiumMatch(
        status=status,
        reason="test",
        bitrix=BitrixPremiumRecord(
            deal_id="100",
            policy_number="P-1",
            premium="$100.00",
            premium_amount="100",
            premium_currency="USD",
            carrier_name="Geico",
        ),
        policy_id=1 if status != "no_match" else None,
        local_policy_number="P-1" if status != "no_match" else None,
        local_premium="$50.00" if changed else "$100.00",
        premium_changed=changed,
    )
