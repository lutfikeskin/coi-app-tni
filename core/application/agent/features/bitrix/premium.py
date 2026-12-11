"""The last premium sync: crm_premium_status."""

from __future__ import annotations

from pydantic import Field

from core.application.agent.contracts import (
    Evidence,
    ToolCall,
    ToolInput,
    ToolResult,
)
from core.application.agent.features.bitrix.common import (
    PREMIUM_SCAN_LIMIT,
    _amount,
)
from core.database import Policy


class PremiumStatusInput(ToolInput):
    limit: int = Field(default=15, ge=1, le=40)


def crm_premium_status(call: ToolCall, args: PremiumStatusInput) -> ToolResult:
    """Local snapshot from the last premium sync; no live CRM call."""

    from sqlalchemy import func

    from core.application.bitrix_sync import BitrixSyncService

    session = call.session
    summary = BitrixSyncService(session).latest_run_summary()
    by_status = dict(
        session.query(Policy.premium_match_status, func.count(Policy.id))
        .filter(Policy.premium_match_status.is_not(None))
        .group_by(Policy.premium_match_status)
        .all()
    )
    rows = (
        session.query(
            Policy.id,
            Policy.policy_number,
            Policy.premium,
            Policy.premium_amount,
            Policy.bitrix_premium,
            Policy.bitrix_premium_amount,
            Policy.premium_source,
            Policy.premium_synced_at,
        )
        .filter(Policy.bitrix_premium_amount.is_not(None), Policy.premium_amount.is_not(None))
        .order_by(Policy.premium_synced_at.desc(), Policy.id.desc())
        .limit(PREMIUM_SCAN_LIMIT + 1)
        .all()
    )
    scan_capped = len(rows) > PREMIUM_SCAN_LIMIT
    mismatches = []
    for row in rows[:PREMIUM_SCAN_LIMIT]:
        crm, recorded = _amount(row.bitrix_premium_amount), _amount(row.premium_amount)
        if crm is not None and recorded is not None and crm != recorded:
            mismatches.append(
                {
                    "policy_id": row.id,
                    "policy_number": row.policy_number,
                    "recorded_premium": row.premium,
                    "crm_premium": row.bitrix_premium,
                    "premium_source": row.premium_source,
                    "synced_at": row.premium_synced_at,
                }
            )
    review = (
        session.query(Policy.id, Policy.policy_number)
        .filter(Policy.premium_match_status == "needs_review")
        .limit(args.limit)
        .all()
    )
    shown = mismatches[: args.limit]
    return ToolResult(
        data={
            "last_sync": {
                "status": summary.status,
                "finished_at": summary.finished_at,
                "fetched": summary.fetched,
                "updated": summary.updated,
                "protected_mismatch": summary.protected_mismatch,
                "failed": summary.failed,
            },
            "match_status_counts": by_status,
            "premium_mismatches": {"total": len(mismatches), "items": shown},
            "needs_review": [{"policy_id": pid, "policy_number": num} for pid, num in review],
        },
        evidence=[Evidence("policy", item["policy_id"]) for item in shown],
        limitations=[
            "From the last Bitrix premium sync, not a live CRM read; run Sync now on the "
            "Bitrix Premiums page for fresh data.",
            *(
                [f"Only the {PREMIUM_SCAN_LIMIT} most recently synced policies were compared."]
                if scan_capped
                else []
            ),
        ],
    )
