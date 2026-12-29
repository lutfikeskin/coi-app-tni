"""View models for policy cancellation, reinstatement, and Pending Cancellations."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from urllib.parse import urlencode

from core import business_time
from core.application.dto.common import PageResult
from core.application.policy_cancellations import (
    CANCELED,
    PENDING_DEFAULT_SORT,
    PENDING_DISMISSED,
    PENDING_OVERDUE_DAYS,
    PENDING_RECENT_DAYS,
    REASONS,
    REASONS_BY_CODE,
    SIDE_LABELS,
    PendingAgeCounts,
    PendingCancellation,
    PendingDecision,
)
from core.application.policy_normalization import format_policy_type_label
from core.database import PolicyCancellationEvent
from integrations.bitrix.client import deal_url
from web.presenters.database import (
    LedgerColumnView,
    LedgerSegmentView,
    ServicingContactView,
    ledger_columns,
    ledger_timing,
    present_servicing_contact,
)

_EVENT_LABELS = {
    CANCELED: "Canceled",
    "reinstated": "Reinstated",
    PENDING_DISMISSED: "Not canceling",
}
_SOURCE_LABELS = {"manual": "Entered in the app", "bitrix": "From Bitrix"}


def _date_label(value: date | None) -> str:
    return value.strftime("%b %d, %Y") if value else ""


def _slash_date(value: date | None) -> str:
    return value.strftime("%m/%d/%Y") if value else ""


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


def present_event(event: PolicyCancellationEvent | PendingDecision) -> CancellationEventView:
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


PENDING_PATH = "/database/pending-cancellations"
_PENDING_SEGMENTS = (
    ("", "All"),
    ("recent", f"Last {PENDING_RECENT_DAYS} days"),
    ("waiting", f"{PENDING_RECENT_DAYS + 1}–{PENDING_OVERDUE_DAYS} days"),
    ("overdue", f"Over {PENDING_OVERDUE_DAYS} days"),
)
# (column key, label, sort field or None, alignment)
_PENDING_COLUMNS = (
    ("policy", "Policy", "policy_number", "left"),
    ("insured", "Insured", "insured_name", "left"),
    ("servicing", "Servicing", None, "left"),
    ("letter", "Letter prepared", "letter", "left"),
    ("expires", "Expires", "expiration", "left"),
)


def pending_href(
    *, query: str = "", age: str = "", sort: str = PENDING_DEFAULT_SORT, page: int = 1
) -> str:
    params = {
        "query": query,
        "age": age,
        "sort": sort if sort != PENDING_DEFAULT_SORT else "",
        "page": page if page != 1 else "",
    }
    encoded = urlencode({key: value for key, value in params.items() if value != ""})
    return PENDING_PATH + (f"?{encoded}" if encoded else "")


def _waiting(issued_at: datetime, today: date) -> tuple[str, str]:
    """(label, tone) for how long the latest letter has waited, in Eastern days."""
    days = (today - business_time.eastern_date(issued_at)).days
    label = "today" if days <= 0 else f"{days} d ago"
    if days > PENDING_OVERDUE_DAYS:
        return label, "urgent"
    if days > PENDING_RECENT_DAYS:
        return label, "soon"
    return label, "none"


@dataclass(frozen=True)
class PendingLetterView:
    issued_label: str
    actor: str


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
    dismiss_action: str
    version: int = 1
    comment: str = ""
    error: str = ""
    cancel_href: str = ""
    bitrix_deal_href: str = ""
    policy_type: str = ""
    status_key: str = ""
    term: str = ""
    letter_date: str = ""
    waiting_label: str = ""
    waiting_tone: str = "none"
    expires_label: str = ""
    relative_label: str = ""
    tone: str = "none"
    servicing: ServicingContactView | None = None
    letters: tuple[PendingLetterView, ...] = ()
    decisions: tuple[CancellationEventView, ...] = ()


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
    segments: tuple[LedgerSegmentView, ...] = ()
    columns: tuple[LedgerColumnView, ...] = ()
    query: str = ""
    age: str = ""
    sort: str = PENDING_DEFAULT_SORT
    start_item: int = 0
    end_item: int = 0
    empty_title: str = ""
    empty_message: str = ""
    has_filters: bool = False
    href: str = PENDING_PATH


def present_pending_cancellations(
    result: PageResult[PendingCancellation],
    *,
    idempotency_key: str,
    counts: PendingAgeCounts | None = None,
    query: str = "",
    age: str = "",
    sort: str = PENDING_DEFAULT_SORT,
    notice: str | None = None,
    notice_tone: str = "success",
    failed_policy_id: int | None = None,
    failed_comment: str = "",
    failed_error: str = "",
    today: date | None = None,
    bitrix_portal_url: str = "",
) -> PendingCancellationsView:
    today = today or business_time.today()
    total_pages = max(1, -(-result.total_items // result.page_size))

    def href(**overrides) -> str:
        values = {"query": query, "age": age, "sort": sort}
        values.update(overrides)
        return pending_href(**values)

    rows = []
    for item in result.items:
        relative, tone, _ = ledger_timing(item, today)
        waiting_label, waiting_tone = _waiting(item.letter_issued_at, today)
        detail_href = f"/database/policies/{item.policy_id}"
        rows.append(
            PendingRowView(
                policy_id=item.policy_id,
                policy_number=item.policy_number or f"Policy #{item.policy_id}",
                detail_href=detail_href,
                cancel_href=f"{detail_href}#policy-cancellation",
                bitrix_deal_href=deal_url(bitrix_portal_url, item.bitrix_deal_id),
                insured_name=item.insured_name or "Unknown insured",
                policy_type=format_policy_type_label(item.policy_type),
                carrier=item.carrier_name or "",
                servicing_name=item.servicing_name or "Unassigned",
                servicing=present_servicing_contact(item.servicing_contact),
                letter_label=_datetime_label(item.letter_issued_at),
                letter_date=business_time.eastern_date(item.letter_issued_at).strftime("%m/%d/%Y"),
                waiting_label=waiting_label,
                waiting_tone=waiting_tone,
                letter_count=item.letter_count,
                letters=tuple(
                    PendingLetterView(
                        issued_label=_datetime_label(letter.issued_at),
                        actor=letter.actor_email or "",
                    )
                    for letter in item.letters
                ),
                decisions=tuple(present_event(decision) for decision in item.decisions),
                status_key=item.status,
                status_label=item.status.replace("_", " ").title(),
                term=(
                    f"{_slash_date(item.effective_date) or '—'} – "
                    f"{_slash_date(item.expiration_date) or '—'}"
                ),
                expires_label=(
                    item.expiration_date.strftime("%m/%d/%Y") if item.expiration_date else "—"
                ),
                relative_label=relative,
                tone=tone,
                dismiss_action=f"{PENDING_PATH}/{item.policy_id}/dismiss",
                version=item.version,
                comment=failed_comment if item.policy_id == failed_policy_id else "",
                error=failed_error if item.policy_id == failed_policy_id else "",
            )
        )
    counts = counts or PendingAgeCounts(result.total_items, 0, 0, 0)
    segment_counts = {
        "": counts.all,
        "recent": counts.recent,
        "waiting": counts.waiting,
        "overdue": counts.overdue,
    }
    segments = tuple(
        LedgerSegmentView(
            key=key,
            label=label,
            count=segment_counts[key],
            selected=age == key,
            href=href(age=key),
        )
        for key, label in _PENDING_SEGMENTS
    )
    start_item = (result.page - 1) * result.page_size + 1 if rows else 0
    end_item = start_item + len(rows) - 1 if rows else 0
    if query:
        empty_title = "No pending cancellations match this search"
        empty_message = "Try a policy number, insured name, VIN, or carrier."
    elif age:
        empty_title = "Nothing in this view"
        empty_message = "Choose another waiting time to see the rest of the list."
    else:
        empty_title = "Nothing is waiting on a cancellation"
        empty_message = (
            "When a cancellation request letter is generated for a policy, it appears here "
            "until the policy is canceled or marked as not canceling."
        )
    return PendingCancellationsView(
        rows=tuple(rows),
        total_items=result.total_items,
        page=result.page,
        total_pages=total_pages,
        previous_href=href(page=result.page - 1) if result.page > 1 else None,
        next_href=href(page=result.page + 1) if result.page < total_pages else None,
        idempotency_key=idempotency_key,
        notice=notice,
        notice_tone=notice_tone,
        segments=segments,
        columns=ledger_columns(_PENDING_COLUMNS, sort, lambda value: href(sort=value)),
        query=query,
        age=age,
        sort=sort,
        start_item=start_item,
        end_item=end_item,
        empty_title=empty_title,
        empty_message=empty_message,
        has_filters=bool(query or age),
        href=href(page=result.page),
    )
