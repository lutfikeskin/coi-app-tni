"""Bitrix premium preview table helpers for the admin page."""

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
                "Changed": _changed_label(match),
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


def _changed_label(match: BitrixPremiumMatch) -> str:
    if match.premium_protected:
        return "Yes (protected)"
    return "Yes" if match.premium_changed else "No"


def _premium_candidates(matches: list[BitrixPremiumMatch]) -> list[BitrixPremiumMatch]:
    return [
        match
        for match in matches
        if match.status == "auto_match"
        and match.premium_changed
        and match.bitrix.has_premium
        and match.policy_id is not None
    ]


def importable_matches(matches: list[BitrixPremiumMatch]) -> list[BitrixPremiumMatch]:
    """Exact matches whose local premium will be replaced by the Bitrix amount."""
    return [match for match in _premium_candidates(matches) if not match.premium_protected]


def protected_matches(matches: list[BitrixPremiumMatch]) -> list[BitrixPremiumMatch]:
    """Exact matches with a different Bitrix amount whose local premium is kept."""
    return [match for match in _premium_candidates(matches) if match.premium_protected]


def link_only_matches(matches: list[BitrixPremiumMatch]) -> list[BitrixPremiumMatch]:
    """Uniquely linked deals that bring no premium change, only link and people."""
    premium = {id(match) for match in _premium_candidates(matches)}
    return [match for match in matches if match.links_policy and id(match) not in premium]


def apply_candidates(matches: list[BitrixPremiumMatch]) -> list[BitrixPremiumMatch]:
    """Every fetched match Import sends to apply, regardless of the table filters.

    Protected matches are included so their deal link and people are still
    recorded; apply keeps their premium.
    """
    return importable_matches(matches) + protected_matches(matches) + link_only_matches(matches)
