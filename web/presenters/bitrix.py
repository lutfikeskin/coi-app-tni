"""Display models for the admin Bitrix premiums workspace."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from urllib.parse import urlencode

from core.application.bitrix_preview_store import StoredBitrixPreview
from core.application.bitrix_sync import (
    FAILURE,
    PARTIAL_FAILURE,
    SKIPPED,
    SUCCESS,
    BitrixSyncResult,
    DealNumberIssue,
    SyncRunSummary,
)
from core.platform.bitrix_config import bitrix_portal_url, resolve_bitrix_webhook_url
from core.platform.config import RuntimeSettings
from integrations.bitrix.client import deal_url
from integrations.bitrix.policy_numbers import UNREADABLE
from integrations.bitrix.premium_import import BitrixPremiumApplyResult, BitrixPremiumMatch
from integrations.bitrix.preview_support import (
    STATUS_OPTIONS,
    filter_matches,
    importable_matches,
    link_only_matches,
    match_rows,
    protected_matches,
)

SYNC_ACTION = "/admin/bitrix-premiums/sync"
PREVIEW_ACTION = "/admin/bitrix-premiums/preview"
APPLY_ACTION = "/admin/bitrix-premiums/apply"
EXPORT_PATH = "/admin/bitrix-premiums/export.csv"

DEFAULT_MAX_RECORDS = 2000
MIN_MAX_RECORDS = 50
MAX_MAX_RECORDS = 10000


@dataclass(frozen=True)
class BitrixSyncStatusView:
    webhook_configured: bool
    sync_running: bool
    status: str
    started_at: str
    finished_at: str
    fetched: str
    updated: str
    skipped_protected: str
    protected_mismatch: str
    failed: str
    sync_action: str
    notice: str | None = None
    notice_tone: str = "neutral"
    kind: str = ""


@dataclass(frozen=True)
class BitrixPreviewCriteriaView:
    max_records: int
    status: str
    changed_only: bool
    fetch_all: bool
    stage_mode: str
    premium_mode: str
    status_options: tuple[str, ...]
    preview_action: str
    webhook_configured: bool


@dataclass(frozen=True)
class BitrixPreviewRowView:
    status: str
    reason: str
    local_policy_number: str
    bitrix_policy_number: str
    local_premium: str
    bitrix_premium: str
    bitrix_has_premium: str
    changed: str
    carrier: str
    stage: str
    expiration: str
    deal_id: str
    policy_id: str
    label: str = ""
    tone: str = ""
    policy_href: str = ""
    deal_href: str = ""


@dataclass(frozen=True)
class BitrixResultTileView:
    label: str
    count: int
    note: str
    href: str = ""
    current: bool = False


@dataclass(frozen=True)
class BitrixPreviewResultsView:
    has_preview: bool
    preview_token: str
    fetched_count: int
    auto_match_count: int
    needs_review_count: int
    no_match_count: int
    ready_to_import_count: int
    protected_count: int
    link_only_count: int
    visible_count: int
    rows: tuple[BitrixPreviewRowView, ...]
    status: str
    changed_only: bool
    status_options: tuple[str, ...]
    export_href: str
    apply_action: str
    filter_action: str
    notice: str | None = None
    notice_tone: str = "neutral"
    tiles: tuple[BitrixResultTileView, ...] = ()


@dataclass(frozen=True)
class BitrixPageView:
    sync: BitrixSyncStatusView
    criteria: BitrixPreviewCriteriaView
    results: BitrixPreviewResultsView


def present_bitrix_sync_status(
    settings: RuntimeSettings,
    summary: SyncRunSummary,
    *,
    sync_running: bool = False,
    notice: str | None = None,
    notice_tone: str = "neutral",
) -> BitrixSyncStatusView:
    display = summary.as_display()
    return BitrixSyncStatusView(
        webhook_configured=bool(resolve_bitrix_webhook_url(settings)),
        sync_running=sync_running,
        status=display["status"],
        started_at=display["started_at"],
        finished_at=display["finished_at"],
        fetched=display["fetched"],
        updated=display["updated"],
        skipped_protected=display["skipped_protected"],
        protected_mismatch=display["protected_mismatch"],
        failed=display["failed"],
        kind=display["kind"],
        sync_action=SYNC_ACTION,
        notice=notice,
        notice_tone=notice_tone,
    )


def format_sync_result_notice(result: BitrixSyncResult) -> str:
    if result.status == SKIPPED:
        extra = next(
            (message for message in result.messages if message), "Another sync is already running."
        )
        return f"Sync skipped. {extra}"
    if result.status == FAILURE:
        return "Sync failed. Try again."
    if result.status == PARTIAL_FAILURE:
        parts = [
            f"Sync finished with errors. {result.fetched:,} fetched, {result.updated:,} updated."
        ]
    else:
        parts = [f"Synced. {result.fetched:,} fetched, {result.updated:,} updated."]
    if result.skipped_protected:
        parts.append(f"{result.skipped_protected:,} left as they were.")
    if result.failed:
        parts.append(f"{result.failed:,} failed.")
    return " ".join(parts)


def sync_result_notice_tone(result: BitrixSyncResult) -> str:
    if result.status == SUCCESS:
        return "success"
    if result.status == FAILURE:
        return "error"
    return "warning"


def format_apply_result_notice(result: BitrixPremiumApplyResult) -> str:
    applied = result.updated_count + result.metadata_updated_count
    if result.failed_count and applied == 0:
        return f"Import failed. {result.failed_count:,} could not be applied."

    parts: list[str] = []
    if result.updated_count:
        parts.append(f"Imported {result.updated_count:,} premiums.")
    if result.metadata_updated_count:
        parts.append(f"{result.metadata_updated_count:,} metadata-only updates.")

    extras: list[str] = []
    if result.skipped_protected_count:
        kept = f"{result.skipped_protected_count:,} protected premiums kept"
        if result.protected_mismatch_count:
            kept += f" ({result.protected_mismatch_count:,} differ from Bitrix)"
        extras.append(kept)
    if result.failed_count:
        extras.append(f"{result.failed_count:,} failed")
    if extras:
        parts.append(", ".join(extras) + ".")
    if result.changed_in_bitrix_count:
        parts.append(
            f"{result.changed_in_bitrix_count:,} changed in Bitrix since the preview and "
            "were not applied. Fetch the preview again to import them."
        )

    if not parts:
        return "No premiums were imported."
    if result.changed_in_bitrix_count and not (
        result.updated_count or result.metadata_updated_count or result.failed_count
    ):
        parts.insert(0, "No premiums were imported.")
    return " ".join(parts)


def apply_result_notice_tone(result: BitrixPremiumApplyResult) -> str:
    if result.failed_count:
        if result.updated_count == 0 and result.metadata_updated_count == 0:
            return "error"
        return "warning"
    if result.changed_in_bitrix_count:
        return "warning"
    return "success"


def present_bitrix_criteria(
    settings: RuntimeSettings,
    *,
    max_records: int = DEFAULT_MAX_RECORDS,
    status: str = "All",
    changed_only: bool = False,
    fetch_all: bool = False,
    stage_mode: str = "sold",
    premium_mode: str = "with_premium",
) -> BitrixPreviewCriteriaView:
    safe_status = status if status in STATUS_OPTIONS else "All"
    safe_stage = stage_mode if stage_mode in {"sold", "all"} else "sold"
    safe_premium = (
        premium_mode if premium_mode in {"with_premium", "include_missing"} else "with_premium"
    )
    bounded = max(MIN_MAX_RECORDS, min(MAX_MAX_RECORDS, int(max_records)))
    return BitrixPreviewCriteriaView(
        max_records=bounded,
        status=safe_status,
        changed_only=bool(changed_only),
        fetch_all=bool(fetch_all),
        stage_mode=safe_stage,
        premium_mode=safe_premium,
        status_options=STATUS_OPTIONS,
        preview_action=PREVIEW_ACTION,
        webhook_configured=bool(resolve_bitrix_webhook_url(settings)),
    )


# How each row reads: exact matches split into those the import will update,
# those it keeps (premium entered here) and those with nothing to change.
_ROW_LABELS = {
    "ready": ("Ready", "status-future"),
    "kept": ("Kept", "status-review"),
    "auto_match": ("Matched", "status-active"),
    "needs_review": ("Review", "status-review"),
    "no_match": ("No match", ""),
}


def _row_state(match: BitrixPremiumMatch, ready: set[int], kept: set[int]) -> str:
    if id(match) in ready:
        return "ready"
    if id(match) in kept:
        return "kept"
    return match.status


def _row_views(
    matches: list[BitrixPremiumMatch],
    *,
    ready: set[int] | None = None,
    kept: set[int] | None = None,
    portal: str = "",
) -> tuple[BitrixPreviewRowView, ...]:
    rows = []
    for match, raw in zip(matches, match_rows(matches), strict=True):
        label, tone = _ROW_LABELS.get(
            _row_state(match, ready or set(), kept or set()), (match.status, "")
        )
        policy_id = str(raw["Local Policy ID"])
        deal_id = str(raw["Bitrix Deal ID"])
        rows.append(
            BitrixPreviewRowView(
                status=str(raw["Status"]),
                reason=str(raw["Reason"]),
                local_policy_number=str(raw["Local Policy #"]),
                bitrix_policy_number=str(raw["Bitrix Policy #"]),
                local_premium=str(raw["Local Premium"]),
                bitrix_premium=str(raw["Bitrix Premium"]),
                bitrix_has_premium=str(raw["Bitrix Has Premium"]),
                changed=str(raw["Changed"]),
                carrier=str(raw["Carrier"]),
                stage=str(raw["Stage"]),
                expiration=str(raw["Expiration"]),
                deal_id=deal_id,
                policy_id=policy_id,
                label=label,
                tone=tone,
                policy_href=f"/database/policies/{policy_id}" if policy_id.isdigit() else "",
                deal_href=deal_url(portal, deal_id) if portal and deal_id else "",
            )
        )
    return tuple(rows)


def present_bitrix_preview_results(
    stored: StoredBitrixPreview | None,
    *,
    status: str = "All",
    changed_only: bool = False,
    notice: str | None = None,
    notice_tone: str = "neutral",
    portal: str = "",
) -> BitrixPreviewResultsView:
    safe_status = status if status in STATUS_OPTIONS else "All"
    matches = list(stored.matches) if stored else []
    counts = Counter(match.status for match in matches)
    importable = importable_matches(matches)
    protected = protected_matches(matches)
    filtered = filter_matches(matches, status=safe_status, changed_only=changed_only)
    query = urlencode({"status": safe_status, "changed_only": "1" if changed_only else "0"})
    export_href = EXPORT_PATH + (f"?{query}" if query else "")
    filter_action = "/admin/bitrix-premiums"

    def tile(label: str, count: int, note: str, tile_status: str = "") -> BitrixResultTileView:
        if not tile_status:
            return BitrixResultTileView(label, count, note)
        href = (
            filter_action
            + "?"
            + urlencode({"status": tile_status, "changed_only": "1" if changed_only else "0"})
        )
        return BitrixResultTileView(label, count, note, href, tile_status == safe_status)

    # The first four tiles filter the table; Ready is the import's count.
    tiles = (
        tile("Fetched", len(matches), "All fetched records", "All"),
        tile(
            "Matched", int(counts.get("auto_match", 0)), "Exact policy number match.", "auto_match"
        ),
        tile(
            "Review",
            int(counts.get("needs_review", 0)),
            "More than one local policy, or the match is unclear.",
            "needs_review",
        ),
        tile("No match", int(counts.get("no_match", 0)), "No local policy found.", "no_match"),
        tile(
            "Ready",
            len(importable),
            "Matched rows whose Bitrix premium differs and can be imported.",
        ),
    )
    return BitrixPreviewResultsView(
        has_preview=stored is not None,
        preview_token=stored.preview_token if stored else "",
        fetched_count=len(matches),
        auto_match_count=int(counts.get("auto_match", 0)),
        needs_review_count=int(counts.get("needs_review", 0)),
        no_match_count=int(counts.get("no_match", 0)),
        ready_to_import_count=len(importable),
        protected_count=len(protected),
        link_only_count=len(link_only_matches(matches)),
        visible_count=len(filtered),
        rows=_row_views(
            filtered,
            ready={id(match) for match in importable},
            kept={id(match) for match in protected},
            portal=portal,
        ),
        tiles=tiles,
        status=safe_status,
        changed_only=bool(changed_only),
        status_options=STATUS_OPTIONS,
        export_href=export_href,
        apply_action=APPLY_ACTION,
        filter_action=filter_action,
        notice=notice,
        notice_tone=notice_tone,
    )


def present_bitrix_page(
    settings: RuntimeSettings,
    summary: SyncRunSummary,
    stored: StoredBitrixPreview | None,
    *,
    sync_running: bool = False,
    sync_notice: str | None = None,
    sync_notice_tone: str = "neutral",
    criteria: BitrixPreviewCriteriaView | None = None,
    preview_notice: str | None = None,
    preview_notice_tone: str = "neutral",
    status: str | None = None,
    changed_only: bool | None = None,
) -> BitrixPageView:
    criteria_view = criteria or present_bitrix_criteria(settings)
    filter_status = status if status is not None else criteria_view.status
    filter_changed = changed_only if changed_only is not None else criteria_view.changed_only
    return BitrixPageView(
        sync=present_bitrix_sync_status(
            settings,
            summary,
            sync_running=sync_running,
            notice=sync_notice,
            notice_tone=sync_notice_tone,
        ),
        criteria=criteria_view,
        results=present_bitrix_preview_results(
            stored,
            status=filter_status,
            changed_only=filter_changed,
            notice=preview_notice,
            notice_tone=preview_notice_tone,
            portal=bitrix_portal_url(settings),
        ),
    )


@dataclass(frozen=True)
class NumberIssueRowView:
    deal_label: str
    deal_href: str
    raw: str
    read_as: str
    policy_label: str
    policy_href: str


@dataclass(frozen=True)
class NumberIssuesView:
    unreadable: tuple[NumberIssueRowView, ...]
    noted: tuple[NumberIssueRowView, ...]

    @property
    def any(self) -> bool:
        return bool(self.unreadable or self.noted)


def present_number_issues(
    settings: RuntimeSettings, issues: list[DealNumberIssue]
) -> NumberIssuesView:
    portal = bitrix_portal_url(settings)

    def row(item: DealNumberIssue) -> NumberIssueRowView:
        return NumberIssueRowView(
            deal_label=f"#{item.deal_id}",
            deal_href=deal_url(portal, item.deal_id),
            raw=item.raw,
            read_as=item.read_as or "—",
            policy_label=item.policy_number or (f"#{item.policy_id}" if item.policy_id else ""),
            policy_href=f"/database/policies/{item.policy_id}" if item.policy_id else "",
        )

    return NumberIssuesView(
        unreadable=tuple(row(item) for item in issues if item.issue == UNREADABLE),
        noted=tuple(row(item) for item in issues if item.issue != UNREADABLE),
    )
