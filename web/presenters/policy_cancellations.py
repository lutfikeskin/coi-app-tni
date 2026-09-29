"""View models for policy cancellation, reinstatement, and Pending Cancellations."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime

from core import business_time
from core.application.dto.common import PageResult
from core.application.policy_cancellations import (
    CANCELED,
    PENDING_DISMISSED,
    REASONS,
    REASONS_BY_CODE,
    SIDE_LABELS,
    PendingCancellation,
)
from core.database import PolicyCancellationEvent

_EVENT_LABELS = {
    CANCELED: "Canceled",
    "reinstated": "Reinstated",
    PENDING_DISMISSED: "Not canceling",
}
_SOURCE_LABELS = {"manual": "Entered in the app", "bitrix": "From Bitrix"}


def _date_label(value: date | None) -> str:
    return value.strftime("%b %d, %Y") if value else ""


def _datetime_label(value: datetime | None) -> str:
    return business_time.format_datetime(value)


@dataclass(frozen=True)
class CancellationEventView:
    kind: str
    kind_label: str
    recorded_label: str
    effective_label: str
    side_label: str
    reason_label: str
    comment: str
    source_label: str


@dataclass(frozen=True)
class ReasonOptionView:
    code: str
    label: str
    selected: bool


@dataclass(frozen=True)
class ReasonGroupView:
    label: str
    options: tuple[ReasonOptionView, ...]


@dataclass(frozen=True)
class PolicyCancellationView:
    policy_id: int
    version: int
    is_canceled: bool
    can_write: bool
    current: CancellationEventView | None
    history: tuple[CancellationEventView, ...]
    reason_groups: tuple[ReasonGroupView, ...]
    cancel_action: str
    reinstate_action: str
    idempotency_key: str
    effective_date: str
    comment: str
    open_form: bool
    message: str | None = None
    errors: dict[str, str] = field(default_factory=dict)


def present_event(event: PolicyCancellationEvent) -> CancellationEventView:
    reason = REASONS_BY_CODE.get(event.reason_code or "")
    return CancellationEventView(
        kind=event.event_type,
        kind_label=_EVENT_LABELS.get(event.event_type, event.event_type),
        recorded_label=_datetime_label(event.created_at),
        effective_label=_date_label(event.effective_date),
        side_label=SIDE_LABELS.get(event.canceled_by or "", ""),
        reason_label=reason.label if reason else "",
        comment=event.comment,
        source_label=_SOURCE_LABELS.get(event.source, event.source),
    )


def present_policy_cancellation(
    *,
    policy_id: int,
    version: int,
    status: str,
    history: list[PolicyCancellationEvent],
    can_write: bool,
    idempotency_key: str,
    reason_code: str = "",
    effective_date: str = "",
    comment: str = "",
    message: str | None = None,
    errors: dict[str, str] | None = None,
) -> PolicyCancellationView:
    is_canceled = status == CANCELED
    current_event = next(
        (event for event in history if event.event_type in {CANCELED, "reinstated"}), None
    )
    current = (
        present_event(current_event)
        if current_event is not None and current_event.event_type == CANCELED and is_canceled
        else None
    )
    groups = []
    for side in ("insured", "carrier"):
        groups.append(
            ReasonGroupView(
                label=SIDE_LABELS[side],
                options=tuple(
                    ReasonOptionView(r.code, r.label, r.code == reason_code)
                    for r in REASONS
                    if r.canceled_by == side
                ),
            )
        )
    return PolicyCancellationView(
        policy_id=policy_id,
        version=version,
        is_canceled=is_canceled,
        can_write=can_write,
        current=current,
        history=tuple(present_event(event) for event in history),
        reason_groups=tuple(groups),
        cancel_action=f"/database/policies/{policy_id}/cancel",
        reinstate_action=f"/database/policies/{policy_id}/reinstate",
        idempotency_key=idempotency_key,
        effective_date=effective_date,
        comment=comment,
        open_form=bool(errors or message),
        message=message,
        errors=dict(errors or {}),
    )


@dataclass(frozen=True)
class PendingRowView:
    policy_id: int
    policy_number: str
    detail_href: str
    insured_name: str
    carrier: str
    servicing_name: str
    letter_label: str
    letter_count: int
    status_label: str
    expiration_label: str
    dismiss_action: str
    version: int = 1
    comment: str = ""
    error: str = ""


@dataclass(frozen=True)
class PendingCancellationsView:
    rows: tuple[PendingRowView, ...]
    total_items: int
    page: int
    total_pages: int
    previous_href: str | None
    next_href: str | None
    idempotency_key: str
    notice: str | None = None
    notice_tone: str = "success"


def present_pending_cancellations(
    result: PageResult[PendingCancellation],
    *,
    idempotency_key: str,
    notice: str | None = None,
    notice_tone: str = "success",
    failed_policy_id: int | None = None,
    failed_comment: str = "",
    failed_error: str = "",
) -> PendingCancellationsView:
    total_pages = max(1, -(-result.total_items // result.page_size))
    base = "/database/pending-cancellations"
    return PendingCancellationsView(
        rows=tuple(
            PendingRowView(
                policy_id=item.policy_id,
                policy_number=item.policy_number or f"Policy #{item.policy_id}",
                detail_href=f"/database/policies/{item.policy_id}",
                insured_name=item.insured_name or "Unknown insured",
                carrier=item.carrier_name or "",
                servicing_name=item.servicing_name or "No servicing contact",
                letter_label=_datetime_label(item.letter_issued_at),
                letter_count=item.letter_count,
                status_label=item.status.replace("_", " ").title(),
                expiration_label=_date_label(item.expiration_date),
                dismiss_action=f"{base}/{item.policy_id}/dismiss",
                version=item.version,
                comment=failed_comment if item.policy_id == failed_policy_id else "",
                error=failed_error if item.policy_id == failed_policy_id else "",
            )
            for item in result.items
        ),
        total_items=result.total_items,
        page=result.page,
        total_pages=total_pages,
        previous_href=f"{base}?page={result.page - 1}" if result.page > 1 else None,
        next_href=f"{base}?page={result.page + 1}" if result.page < total_pages else None,
        idempotency_key=idempotency_key,
        notice=notice,
        notice_tone=notice_tone,
    )
