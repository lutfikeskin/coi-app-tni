"""View models for the Bitrix Contacts admin page."""

from __future__ import annotations

from dataclasses import dataclass

from integrations.bitrix.contact_import import (
    ADOPTABLE,
    CONFLICT,
    CONFLICT_REASON,
    NO_DEAL,
    READY_EXISTING,
    READY_NEW,
    REFRESH,
    REVIEW,
    REVIEW_REASONS,
    BitrixContactApplyResult,
    BitrixContactPreview,
    BitrixContactRow,
)

_GROUPS = (
    (READY_NEW, "New contact", "A person is created from the Bitrix contact and assigned."),
    (
        READY_EXISTING,
        "Existing contact",
        "Assigned to a person already imported from Bitrix.",
    ),
    (REFRESH, "Refresh details", "Already linked. Phones and emails are brought up to date."),
    (
        ADOPTABLE,
        "Attach to current contact",
        "These policies already have a servicing contact with no Bitrix link. Tick the ones "
        "where the Bitrix contact is the same person to add their phones and emails.",
    ),
    (
        CONFLICT,
        "Conflict",
        "The servicing contact is linked to a different Bitrix contact. Nothing is written.",
    ),
    (
        REVIEW,
        "Needs review",
        "Nothing is written. Unassigned ones stay in the Needs assignment queue.",
    ),
    (
        NO_DEAL,
        "No Bitrix deal",
        "No Bitrix deal matched these policy numbers. They stay in the Needs assignment queue.",
    ),
)


@dataclass(frozen=True)
class ContactRowView:
    policy_id: int
    policy_number: str
    policy_href: str
    insured_name: str
    contact_name: str
    phone: str
    email: str
    note: str
    selected: bool = False


@dataclass(frozen=True)
class ContactGroupView:
    status: str
    title: str
    description: str
    rows: tuple[ContactRowView, ...]
    collapsed: bool


@dataclass(frozen=True)
class ContactMetricView:
    label: str
    value: int


@dataclass(frozen=True)
class AppliedView:
    summary: str
    tone: str
    skipped: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class BitrixContactsPageView:
    connected: bool
    has_preview: bool
    preview_token: str
    complete: bool
    metrics: tuple[ContactMetricView, ...]
    groups: tuple[ContactGroupView, ...]
    ready_count: int
    adoptable_count: int
    adopt_all: bool
    notice: str | None
    notice_tone: str
    applied: AppliedView | None


def _note(row: BitrixContactRow) -> str:
    if row.status == REVIEW:
        return REVIEW_REASONS.get(row.reason or "", row.reason or "")
    if row.status == CONFLICT:
        return CONFLICT_REASON
    if row.name_differs:
        return "Name differs in Bitrix"
    return ""


def _row_view(row: BitrixContactRow, selected: set[int], adopt_all: bool) -> ContactRowView:
    return ContactRowView(
        policy_id=row.policy_id,
        policy_number=row.policy_number,
        policy_href=f"/database/policies/{row.policy_id}",
        insured_name=row.insured_name,
        contact_name=row.contact_name,
        phone=row.primary_phone,
        email=row.primary_email,
        note=_note(row),
        selected=row.status == ADOPTABLE and (adopt_all or row.policy_id in selected),
    )


def present_bitrix_contacts_page(
    *,
    connected: bool,
    preview: BitrixContactPreview | None,
    preview_token: str = "",
    selected_adoptions: set[int] | None = None,
    adopt_all: bool = False,
    notice: str | None = None,
    notice_tone: str = "neutral",
    applied: AppliedView | None = None,
) -> BitrixContactsPageView:
    selected = set(selected_adoptions or ())
    rows = preview.rows if preview is not None else ()
    counts = preview.counts() if preview is not None else {}
    groups = []
    for status, title, description in _GROUPS:
        group_rows = tuple(
            _row_view(row, selected, adopt_all) for row in rows if row.status == status
        )
        if group_rows:
            groups.append(
                ContactGroupView(
                    status=status,
                    title=title,
                    description=description,
                    rows=group_rows,
                    collapsed=status == NO_DEAL,
                )
            )
    metrics = tuple(ContactMetricView(title, counts.get(status, 0)) for status, title, _ in _GROUPS)
    return BitrixContactsPageView(
        connected=connected,
        has_preview=preview is not None,
        preview_token=preview_token,
        complete=preview.complete if preview is not None else True,
        metrics=metrics,
        groups=tuple(groups),
        ready_count=sum(counts.get(s, 0) for s in (READY_NEW, READY_EXISTING, REFRESH)),
        adoptable_count=counts.get(ADOPTABLE, 0),
        adopt_all=adopt_all,
        notice=notice,
        notice_tone=notice_tone,
        applied=applied,
    )


def _plural(count: int, singular: str, plural: str | None = None) -> str:
    return f"{count} {singular if count == 1 else (plural or singular + 's')}"


def present_apply_result(
    result: BitrixContactApplyResult, policy_numbers: dict[int, str]
) -> AppliedView:
    parts = []
    if result.linked_new:
        parts.append(f"created and linked {_plural(result.linked_new, 'new contact')}")
    if result.linked_existing:
        policies = _plural(result.linked_existing, "policy", "policies")
        parts.append(f"assigned existing contacts to {policies}")
    if result.adopted:
        parts.append(f"attached Bitrix details to {_plural(result.adopted, 'current contact')}")
    if result.refreshed:
        parts.append(f"refreshed {_plural(result.refreshed, 'contact')}")
    summary = ("Done: " + "; ".join(parts) + ".") if parts else "Nothing needed changing."
    if result.unchanged:
        summary += f" {result.unchanged} already up to date."
    if result.skipped:
        summary += f" {_plural(len(result.skipped), 'policy', 'policies')} skipped."
    return AppliedView(
        summary=summary,
        tone="error" if result.skipped else "success",
        skipped=tuple(
            (policy_numbers.get(policy_id, f"Policy #{policy_id}"), detail)
            for policy_id, _reason, detail in result.skipped
        ),
    )
