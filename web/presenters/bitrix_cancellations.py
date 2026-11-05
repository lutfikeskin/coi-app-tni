"""View models for the Bitrix Cancellations admin page."""

from __future__ import annotations

from dataclasses import dataclass

from core.application.policy_cancellations import REASONS, REASONS_BY_CODE, SIDE_LABELS
from integrations.bitrix.cancellation_import import (
    ALREADY_CANCELED,
    NEEDS_REASON,
    READY,
    REVIEW,
    REVIEW_REASONS,
    BitrixCancellationApplyResult,
    BitrixCancellationPreview,
)

_GROUPS = (
    (READY, "Ready", "Bitrix gives the reason. These are canceled when you confirm below."),
    (
        NEEDS_REASON,
        "Needs a reason",
        "Bitrix has no reason dropdown value. Pick the reason; the Bitrix text becomes the "
        "comment and can be edited. Rows left without a reason are skipped.",
    ),
    (REVIEW, "Needs review", "Nothing is written. Check these in Bitrix or on the policy."),
    (ALREADY_CANCELED, "Already canceled", "Canceled here already. Nothing is written."),
)


@dataclass(frozen=True)
class ReasonOption:
    code: str
    label: str
    selected: bool


@dataclass(frozen=True)
class ReasonGroup:
    label: str
    options: tuple[ReasonOption, ...]


@dataclass(frozen=True)
class CancellationRowView:
    policy_id: int
    deal_id: str
    policy_number: str
    policy_href: str
    insured_name: str
    cancel_date: str
    reason_label: str
    bitrix_text: str
    comment: str
    note: str
    reason_groups: tuple[ReasonGroup, ...]


@dataclass(frozen=True)
class CancellationGroupView:
    status: str
    title: str
    description: str
    rows: tuple[CancellationRowView, ...]


@dataclass(frozen=True)
class BitrixCancellationsPageView:
    connected: bool
    has_preview: bool
    preview_token: str
    complete: bool
    canceled_deals: int
    unmatched_deals: int
    counts: tuple[tuple[str, int], ...]
    groups: tuple[CancellationGroupView, ...]
    actionable: int
    # Ready rows are canceled on apply; needs-reason rows only once given a reason.
    ready_count: int
    selected_count: int
    notice: str | None
    notice_tone: str
    applied_summary: str | None
    applied_skipped: tuple[tuple[str, str], ...]


def _reason_groups(selected: str) -> tuple[ReasonGroup, ...]:
    return tuple(
        ReasonGroup(
            label=SIDE_LABELS[side],
            options=tuple(
                ReasonOption(r.code, r.label, r.code == selected)
                for r in REASONS
                if r.canceled_by == side
            ),
        )
        for side in ("insured", "carrier")
    )


def present_bitrix_cancellations_page(
    *,
    connected: bool,
    preview: BitrixCancellationPreview | None,
    preview_token: str = "",
    choices: dict[str, tuple[str, str]] | None = None,
    notice: str | None = None,
    notice_tone: str = "neutral",
    applied: BitrixCancellationApplyResult | None = None,
    policy_numbers: dict[int, str] | None = None,
) -> BitrixCancellationsPageView:
    choices = choices or {}
    rows = preview.rows if preview is not None else ()
    counts = preview.counts() if preview is not None else {}
    groups = []
    for status, title, description in _GROUPS:
        group_rows = []
        for row in rows:
            if row.status != status:
                continue
            chosen_reason, chosen_comment = choices.get(row.deal_id, ("", ""))
            reason = REASONS_BY_CODE.get(row.reason_code or "")
            group_rows.append(
                CancellationRowView(
                    policy_id=row.policy_id,
                    deal_id=row.deal_id,
                    policy_number=row.policy_number or f"Policy #{row.policy_id}",
                    policy_href=f"/database/policies/{row.policy_id}",
                    insured_name=row.insured_name,
                    cancel_date=row.cancel_date.strftime("%b %d, %Y") if row.cancel_date else "",
                    reason_label=reason.label if reason else "",
                    bitrix_text=row.bitrix_reason_text,
                    comment=chosen_comment or row.default_comment,
                    note=REVIEW_REASONS.get(row.review_reason or "", ""),
                    reason_groups=_reason_groups(chosen_reason or row.reason_code or ""),
                )
            )
        if group_rows:
            groups.append(CancellationGroupView(status, title, description, tuple(group_rows)))
    summary = None
    skipped: tuple[tuple[str, str], ...] = ()
    if applied is not None:
        numbers = policy_numbers or {}
        summary = f"Canceled {applied.canceled} polic{'y' if applied.canceled == 1 else 'ies'}."
        if applied.skipped:
            summary += f" {len(applied.skipped)} skipped."
        skipped = tuple(
            (numbers.get(policy_id, f"Policy #{policy_id}"), why)
            for policy_id, why in applied.skipped
        )
    return BitrixCancellationsPageView(
        connected=connected,
        has_preview=preview is not None,
        preview_token=preview_token,
        complete=preview.complete if preview is not None else True,
        canceled_deals=preview.canceled_deals if preview is not None else 0,
        unmatched_deals=preview.unmatched_deals if preview is not None else 0,
        counts=tuple((title, counts.get(status, 0)) for status, title, _ in _GROUPS),
        groups=tuple(groups),
        # An incomplete read can be previewed but never applied.
        ready_count=counts.get(READY, 0) if preview is None or preview.complete else 0,
        selected_count=(
            counts.get(READY, 0)
            + sum(
                1
                for group in groups
                if group.status == NEEDS_REASON
                for row in group.rows
                if any(option.selected for rg in row.reason_groups for option in rg.options)
            )
            if preview is None or preview.complete
            else 0
        ),
        actionable=(
            counts.get(READY, 0) + counts.get(NEEDS_REASON, 0)
            if preview is None or preview.complete
            else 0
        ),
        notice=notice,
        notice_tone=notice_tone,
        applied_summary=summary,
        applied_skipped=skipped,
    )
