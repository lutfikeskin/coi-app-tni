"""Shared Bitrix premium preview table helpers for Streamlit and web."""

from __future__ import annotations

from integrations.bitrix.premium_import import BitrixPremiumMatch

STATUS_OPTIONS = ("All", "auto_match", "needs_review", "no_match")


def match_rows(matches: list[BitrixPremiumMatch]) -> list[dict]:
    rows: list[dict] = []
    for match in matches:
        rows.append(
            {
                "Status": match.status,
                "Reason": match.reason,
                "Local Policy #": match.local_policy_number or "",
                "Bitrix Policy #": match.bitrix.policy_number,
                "Local Premium": match.local_premium or "",
                "Bitrix Premium": match.bitrix.premium or "",
                "Bitrix Has Premium": "Yes" if match.bitrix.has_premium else "No",
                "Changed": "Yes" if match.premium_changed else "No",
                "Carrier": match.bitrix.carrier_name or "",
                "Stage": match.bitrix.stage_name or match.bitrix.stage_id or "",
                "Expiration": match.bitrix.expiration_date or "",
                "Bitrix Deal ID": match.bitrix.deal_id,
                "Local Policy ID": str(match.policy_id or ""),
            }
        )
    return rows


def filter_matches(
    matches: list[BitrixPremiumMatch],
    *,
    status: str,
    changed_only: bool,
) -> list[BitrixPremiumMatch]:
    filtered = matches
    if status != "All":
        filtered = [match for match in filtered if match.status == status]
    if changed_only:
        filtered = [match for match in filtered if match.premium_changed]
    return filtered


def link_only_matches(matches: list[BitrixPremiumMatch]) -> list[BitrixPremiumMatch]:
    """Uniquely linked deals that bring no premium change, only link and people."""
    importable = {id(match) for match in importable_matches(matches)}
    return [match for match in matches if match.links_policy and id(match) not in importable]


def importable_matches(matches: list[BitrixPremiumMatch]) -> list[BitrixPremiumMatch]:
    return [
        match
        for match in matches
        if match.status == "auto_match"
        and match.premium_changed
        and match.bitrix.has_premium
        and match.policy_id is not None
    ]
