from __future__ import annotations

from core.database import IntegrationSyncRun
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


def importable_matches(matches: list[BitrixPremiumMatch]) -> list[BitrixPremiumMatch]:
    return [
        match
        for match in matches
        if match.status == "auto_match"
        and match.premium_changed
        and match.bitrix.has_premium
        and match.policy_id is not None
    ]


def format_sync_run_summary(run: IntegrationSyncRun | None) -> dict[str, str]:
    if run is None:
        return {
            "status": "Never run",
            "started_at": "—",
            "finished_at": "—",
            "fetched": "0",
            "updated": "0",
            "skipped_protected": "0",
            "protected_mismatch": "0",
            "failed": "0",
        }
    metadata = run.metadata_json if isinstance(run.metadata_json, dict) else {}
    return {
        "status": run.status,
        "started_at": str(run.started_at or "—"),
        "finished_at": str(run.finished_at or "—"),
        "fetched": f"{run.fetched:,}",
        "updated": f"{run.updated:,}",
        "skipped_protected": f"{run.skipped_protected:,}",
        "protected_mismatch": f"{int(metadata.get('protected_mismatch') or 0):,}",
        "failed": f"{run.failed:,}",
    }
