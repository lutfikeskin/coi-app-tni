"""Display-only view models for the policy database workspace."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from dataclasses import field as dataclass_field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode

from core import business_time
from core.application.dto.common import PageResult
from core.application.dto.customers import (
    CustomerDetail,
    CustomerSearchQuery,
    CustomerSegmentCounts,
    CustomerSummary,
    ServicingContactSummary,
)
from core.application.dto.operations import RecentReportJob
from core.application.dto.policies import (
    EXPIRING_SEGMENT_DAYS,
    AssignmentCandidate,
    AssignmentGroup,
    AssignmentReasonCounts,
    CoverageSummary,
    CustomerAssignmentContext,
    PolicyDetail,
    PolicyHistoryEntry,
    PolicySearchQuery,
    PolicySegmentCounts,
    PolicySummary,
)
from core.application.dto.reports import (
    ReportPreview,
)
from core.application.policy_collection_edits import (
    coverage_code_options,
    eligible_vehicle_options,
    interest_type_options,
)
from core.application.policy_normalization import format_policy_type_label
from core.insured_entity import is_organization_name
from integrations.bitrix.client import deal_url
from policyextract._util.premium import parse_premium_parts
from policyextract.ontology.display import coverage_display_order, format_currency
from policyextract.ontology.registry import COVERAGE_REGISTRY
from web.presenters.history_display import (
    COLLECTION_FIELDS,
    hide_in_minimal,
    history_collection_delta_values,
    history_event_label,
    history_field_label,
    history_minimal_value,
    history_raw_value,
    history_values_equal,
)

ASSIGNMENT_QUEUE_PATH = "/database/needs-customer-assignment"


@dataclass(frozen=True)
class AssignmentCandidateView:
    id: int
    label: str
    secondary: str
    select_value: str


@dataclass(frozen=True)
class CustomerAssignmentView:
    policy_id: int
    version: int
    policy_number: str
    named_insured: str
    account_id: int | None
    account_display_name: str
    back_href: str
    form_action: str
    idempotency_key: str
    customer_candidates: tuple[AssignmentCandidateView, ...]
    account_candidates: tuple[AssignmentCandidateView, ...]
    customer_query: str
    account_query: str
    selected_customer_id: str
    selected_account_id: str
    create_first_name: str = ""
    create_last_name: str = ""
    create_separate_account: bool = False
    message: str | None = None
    message_tone: str = "danger"
    errors: dict[str, str] | None = None


@dataclass(frozen=True)
class PolicyBitrixView:
    deal_href: str
    contact_email: str
    sales_manager: str
    responsible_agent: str
    synced_label: str


@dataclass(frozen=True)
class ContactPointView:
    kind_label: str
    value: str
    href: str
    label: str
    source_label: str


@dataclass(frozen=True)
class ServicingContactView:
    name: str
    customer_href: str
    phone: str
    phone_href: str
    email: str
    email_href: str
    other_points: tuple[ContactPointView, ...]


@dataclass(frozen=True)
class PolicyFieldView:
    label: str
    value: str


@dataclass(frozen=True)
class PolicyCoverageRowView:
    name: str
    scope: str
    limit: str
    deductible: str


@dataclass(frozen=True)
class PolicyVehicleRowView:
    year: str
    make_model: str
    vin: str
    vehicle_type: str


@dataclass(frozen=True)
class PolicyDriverRowView:
    name: str
    license_number: str
    is_excluded: bool


@dataclass(frozen=True)
class PolicyInterestRowView:
    name: str
    interest_type: str
    address: str


@dataclass(frozen=True)
class PolicyGlClassificationRowView:
    class_code: str
    description: str
    premium_basis: str
    exposure: str
    location_number: str


@dataclass(frozen=True)
class PolicyGlDetailsView:
    coverage_trigger: str
    retroactive_date: str
    aggregate_applies_per: str
    deductible_or_sir: str
    endorsements: tuple[str, ...]
    form_numbers: tuple[str, ...]
    classifications: tuple[PolicyGlClassificationRowView, ...]
    has_details: bool


@dataclass(frozen=True)
class PolicyDetailView:
    policy: PolicyDetail
    status_label: str
    term: str
    updated_back_href: str
    updated_back_label: str
    history_href: str
    editors: dict
    policy_type_label: str = ""
    notice: str | None = None
    notice_tone: str = "success"
    bitrix: PolicyBitrixView | None = None
    servicing_contact: ServicingContactView | None = None
    assignment_href: str = ""
    # Section Edit links render only for people who may save the edit.
    can_edit: bool = False
    no_loss_href: str = ""
    cancellation_href: str = ""
    initial: str = "?"
    effective_label: str = "—"
    expiration_label: str = "—"
    relative_label: str = ""
    relative_tone: str = "none"
    fields: tuple[PolicyFieldView, ...] = ()
    coverage_rows: tuple[PolicyCoverageRowView, ...] = ()
    vehicle_rows: tuple[PolicyVehicleRowView, ...] = ()
    driver_rows: tuple[PolicyDriverRowView, ...] = ()
    interest_rows: tuple[PolicyInterestRowView, ...] = ()
    gl_details: PolicyGlDetailsView | None = None
    hide_empty_auto_schedules: bool = False


@dataclass(frozen=True)
class CustomerEntityView:
    name: str
    type_label: str
    metadata: str


@dataclass(frozen=True)
class CustomerPolicyView:
    detail_href: str
    policy_number: str
    policy_type: str
    carrier: str
    term: str
    status_key: str
    status_label: str
    insured: str = ""
    effective_label: str = "—"
    expiration_label: str = "—"
    relative_label: str = ""
    relative_tone: str = "none"
    premium: str = ""
    is_active: bool = False
    # Set only for active policies and people who may compose certificates.
    create_coi_href: str = ""


@dataclass(frozen=True)
class CustomerCertificateView:
    issued_label: str
    holder: str
    policies: tuple[tuple[str, str], ...]
    delivery_label: str
    actor: str


@dataclass(frozen=True)
class CustomerDetailView:
    id: int
    full_name: str
    email: str
    phone: str
    created_label: str
    needs_real_name_entry: bool
    version: int
    show_personal_name_repair: bool
    account_name: str
    account_detail: str
    party_name: str
    party_detail: str
    entities: tuple[CustomerEntityView, ...]
    aliases: tuple[CustomerEntityView, ...]
    policies: tuple[CustomerPolicyView, ...]
    is_orphan: bool
    back_href: str
    personal_name_action: str
    entities_action: str
    entity_type_options: tuple[tuple[str, str], ...]
    identity_message: str | None = None
    identity_message_tone: str = "neutral"
    identity_errors: dict[str, str] | None = None
    personal_name_value: str = ""
    entity_name_value: str = ""
    entity_type_value: str = "business"
    # Which identity form produced identity_message: "personal_name" or "entities".
    identity_action: str = ""
    initials: str = "?"
    status_key: str = "active"
    status_label: str = "Active"
    also_known_as: str = ""
    active_count: int = 0
    premium_total: str = ""
    premium_missing: int = 0
    next_expiration_label: str = ""
    next_expiration_relative: str = ""
    next_expiration_tone: str = "none"
    certificates_last_year: int = 0
    certificate_count: int = 0
    since_label: str = ""
    recent_certificates: tuple[CustomerCertificateView, ...] = ()


@dataclass(frozen=True)
class PolicyEditorView:
    policy_id: int
    policy_number: str
    version: int
    values: dict[str, str]
    errors: dict[str, str]
    message: str | None
    cancel_href: str
    # Stored values, so a re-rendered draft still marks what differs from them.
    originals: dict[str, str] = dataclass_field(default_factory=dict)


@dataclass(frozen=True)
class PolicyHistoryChangeView:
    field: str
    old_value: str
    new_value: str
    old_raw: str
    new_raw: str
    show_in_minimal: bool = True


@dataclass(frozen=True)
class PolicyHistoryEntryView:
    id: int
    href: str
    entry_key: str
    timestamp: str
    source: str
    event_type: str
    version_label: str
    changes: tuple[PolicyHistoryChangeView, ...]
    selected: bool = False
    compact: bool = False
    summary: str = ""
    details_label: str = ""
    has_minimal_changes: bool = True


@dataclass(frozen=True)
class PolicyHistoryView:
    policy_id: int
    detail_href: str
    page: int
    entries: tuple[PolicyHistoryEntryView, ...]
    selected_entry: PolicyHistoryEntryView | None
    total_items: int
    page_label: str
    previous_href: str | None
    next_href: str | None


@dataclass(frozen=True)
class VehicleEditorRowView:
    index: int
    values: dict[str, str]
    errors: dict[str, str]
    # Saved-policy table editor: fields kept behind the row's More toggle.
    more_hint: str = ""
    more_open: bool = False


@dataclass(frozen=True)
class VehicleEditorView:
    policy_id: int
    version: int
    rows: tuple[VehicleEditorRowView, ...]
    message: str | None
    collection_error: str | None
    cancel_href: str


@dataclass(frozen=True)
class DriverEditorRowView:
    index: int
    values: dict[str, str]
    errors: dict[str, str]


@dataclass(frozen=True)
class DriverEditorView:
    policy_id: int
    version: int
    rows: tuple[DriverEditorRowView, ...]
    message: str | None
    collection_error: str | None
    cancel_href: str


@dataclass(frozen=True)
class CoverageEditorRowView:
    index: int
    values: dict[str, str]
    errors: dict[str, str]
    # Saved-policy table editor: the limit field(s) shown in the Limit cell;
    # every other limit field and the vehicle sit behind the row's More toggle.
    limit_fields: tuple[str, ...] = ("combined_single_limit",)
    more_fields: tuple[str, ...] = ()
    more_hint: str = ""
    more_open: bool = False
    # Shown under the coverage type, as the read table shows the vehicle.
    vehicle_hint: str = ""


@dataclass(frozen=True)
class CoverageEditorView:
    policy_id: int
    version: int
    rows: tuple[CoverageEditorRowView, ...]
    code_options: tuple[tuple[str, str], ...]
    vehicle_options: tuple[tuple[str, str], ...]
    message: str | None
    collection_error: str | None
    cancel_href: str
    # Coverage code -> the limit field(s) its Limit cell edits, for new rows.
    limit_shapes: dict[str, tuple[str, ...]] = dataclass_field(default_factory=dict)


@dataclass(frozen=True)
class InterestEditorRowView:
    index: int
    values: dict[str, str]
    errors: dict[str, str]


@dataclass(frozen=True)
class InterestEditorView:
    policy_id: int
    version: int
    rows: tuple[InterestEditorRowView, ...]
    type_options: tuple[str, ...]
    message: str | None
    collection_error: str | None
    cancel_href: str


@dataclass(frozen=True)
class PolicyDeleteView:
    policy_id: int
    version: int
    policy_number: str
    impact_rows: tuple[tuple[str, int], ...]
    retained_rows: tuple[tuple[str, int], ...]
    customer_message: str
    blocked: bool
    message: str | None
    confirmation: str
    cancel_href: str


@dataclass(frozen=True)
class PolicyDeleteLinkView:
    policy_id: int


def _date_label(value: date | None) -> str:
    return value.strftime("%b %d, %Y") if value else "Not available"


def _datetime_label(value: datetime) -> str:
    """The Eastern calendar date of a stored timestamp."""
    return business_time.eastern_date(value).strftime(business_time.DATE_FORMAT)


def _status_label(value: str) -> str:
    return value.replace("_", " ").title()


_LEDGER_SEGMENTS = (
    ("", "All"),
    ("active", "Active"),
    ("expiring", f"Expiring ≤ {EXPIRING_SEGMENT_DAYS} d"),
    ("future", "Future"),
    ("inactive", "Inactive"),
    ("canceled", "Canceled"),
)
# (column key, label, sort field or None, alignment)
_LEDGER_COLUMNS = (
    ("policy", "Policy", "policy_number", "left"),
    ("insured", "Insured", "insured_name", "left"),
    ("carrier", "Carrier", "carrier", "left"),
    ("expires", "Expires", "expiration", "left"),
    ("servicing", "Servicing", "servicing", "left"),
    ("updated", "Updated", "updated", "left"),
    ("premium", "Premium", "premium", "right"),
)
_COLUMN_HINTS = {"premium": "Policies without a recorded amount are listed last."}
# The default sort: best match while searching, otherwise most recently updated.
POLICY_DEFAULT_SORT = "relevance"
# Columns whose first click sorts newest first.
_RECENT_FIRST = frozenset({"updated"})
_LEDGER_URGENT_DAYS = 30
_LEDGER_PREVIEW_LIMIT = 5
_LEDGER_GROUPS = (
    ("urgent", f"Expiring within {_LEDGER_URGENT_DAYS} days"),
    ("soon", f"{_LEDGER_URGENT_DAYS + 1}–{EXPIRING_SEGMENT_DAYS} days"),
    ("later", f"Active beyond {EXPIRING_SEGMENT_DAYS} days · future"),
    ("inactive", "Expired & canceled"),
)


@dataclass(frozen=True)
class LedgerRowView:
    id: int
    detail_href: str
    preview_href: str
    policy_number: str
    insured_name: str
    policy_type: str
    carrier: str
    expires_label: str
    relative_label: str
    tone: str
    servicing: str
    premium: str
    status_key: str
    bucket: str
    bitrix_deal_href: str = ""
    updated_label: str = ""


@dataclass(frozen=True)
class LedgerGroupView:
    key: str
    label: str
    rows: tuple[LedgerRowView, ...]


@dataclass(frozen=True)
class LedgerSegmentView:
    key: str
    label: str
    count: int
    selected: bool
    href: str


@dataclass(frozen=True)
class LedgerColumnView:
    key: str
    label: str
    align: str
    sort_href: str | None
    aria_sort: str | None
    arrow: str
    hint: str = ""


@dataclass(frozen=True)
class PolicyLedgerView:
    rows: tuple[LedgerRowView, ...]
    groups: tuple[LedgerGroupView, ...]
    grouped: bool
    group_toggle_href: str
    clear_type_href: str
    segments: tuple[LedgerSegmentView, ...]
    columns: tuple[LedgerColumnView, ...]
    policy_type: str
    query: str
    status: str
    sort: str
    page: int
    total_pages: int
    total_items: int
    start_item: int
    end_item: int
    previous_href: str | None
    next_href: str | None
    empty_title: str | None
    empty_message: str | None
    has_filters: bool


@dataclass(frozen=True)
class PolicyPreviewCoverageView:
    name: str
    limit: str
    deductible: str


@dataclass(frozen=True)
class PolicyPreviewVehicleView:
    label: str
    vin: str
    vehicle_type: str


@dataclass(frozen=True)
class PolicyPreviewInterestView:
    name: str
    interest_type: str


@dataclass(frozen=True)
class PolicyPreviewView:
    policy_id: int
    status_key: str
    status_label: str
    term: str
    carrier: str
    naic: str
    premium: str
    address: str
    coverages: tuple[PolicyPreviewCoverageView, ...]
    coverage_total: int
    vehicles: tuple[PolicyPreviewVehicleView, ...]
    vehicle_total: int
    interests: tuple[PolicyPreviewInterestView, ...]
    interest_total: int
    create_coi_href: str
    detail_href: str
    bitrix: PolicyBitrixView | None = None
    # Set when the policy has no servicing customer yet.
    assign_href: str = ""


def _ledger_href(
    *, query: str, status: str, sort: str, grouped: bool, page: int = 1, policy_type: str = ""
) -> str:
    params = {
        "policy_type": policy_type,
        "query": query,
        "status": status,
        "sort": sort if sort != POLICY_DEFAULT_SORT else "",
        "group": "1" if grouped else "0",
        "page": page if page != 1 else "",
    }
    encoded = urlencode({key: value for key, value in params.items() if value != ""})
    return "/database/policies" + (f"?{encoded}" if encoded else "")


def ledger_timing(item: PolicySummary, today: date) -> tuple[str, str, str]:
    """Return (relative label, tone, group bucket) for one policy row.

    ``item`` needs only ``status``, ``effective_date`` and ``expiration_date``.
    """
    expiration = item.expiration_date
    if item.status == "future":
        if item.effective_date:
            return f"starts in {(item.effective_date - today).days} d", "none", "later"
        return "future", "none", "later"
    if item.status != "active":
        if item.status == "expired" and expiration and expiration < today:
            return f"expired {(today - expiration).days} d ago", "none", "inactive"
        return _status_label(item.status).lower(), "none", "inactive"
    if expiration is None:
        return "no expiration", "none", "later"
    days = (expiration - today).days
    if days < 0:
        return f"expired {-days} d ago", "none", "inactive"
    if days <= _LEDGER_URGENT_DAYS:
        return f"in {days} d", "urgent", "urgent"
    if days <= EXPIRING_SEGMENT_DAYS:
        return f"in {days} d", "soon", "soon"
    return f"in {days} d", "none", "later"


def ledger_columns(
    specs: tuple[tuple[str, str, str | None, str], ...],
    sort: str,
    sort_href: Callable[[str], str],
    *,
    recent_first: frozenset[str] = frozenset(),
) -> tuple[LedgerColumnView, ...]:
    """Ledger header columns from (key, label, sort field or None, alignment) specs.

    A sortable column links to its ascending sort (descending for a field in
    ``recent_first``), or flips direction when active.
    """
    sort_field, _, direction = sort.rpartition("_")
    columns = []
    for key, label, field, align in specs:
        if field is None:
            columns.append(LedgerColumnView(key, label, align, None, None, ""))
            continue
        active = field == sort_field
        if active:
            next_direction = "asc" if direction == "desc" else "desc"
        else:
            next_direction = "desc" if field in recent_first else "asc"
        columns.append(
            LedgerColumnView(
                key=key,
                label=label,
                align=align,
                sort_href=sort_href(f"{field}_{next_direction}"),
                aria_sort=(
                    ("descending" if direction == "desc" else "ascending") if active else "none"
                ),
                arrow=("↓" if direction == "desc" else "↑") if active else "↕",
            )
        )
    return tuple(columns)


def _shown_sort(sort: str, search: str) -> str:
    """The sort a ledger header shows: the default reads as recently updated unless searching."""
    return "updated_desc" if sort == POLICY_DEFAULT_SORT and not search else sort


def present_policy_ledger(
    result: PageResult[PolicySummary],
    query: PolicySearchQuery,
    counts: PolicySegmentCounts,
    *,
    grouped: bool = True,
    today: date | None = None,
    bitrix_portal_url: str = "",
) -> PolicyLedgerView:
    today = today or business_time.today()
    rows = []
    for item in result.items:
        relative, tone, bucket = ledger_timing(item, today)
        rows.append(
            LedgerRowView(
                id=item.id,
                detail_href=f"/database/policies/{item.id}",
                preview_href=f"/database/policies/{item.id}/preview",
                policy_number=item.policy_number or "No policy number",
                insured_name=item.insured_name,
                policy_type=format_policy_type_label(item.policy_type),
                carrier=item.carrier_name or item.underwriter_name or "Not recorded",
                expires_label=(
                    item.expiration_date.strftime("%m/%d/%Y") if item.expiration_date else "—"
                ),
                relative_label=relative,
                tone=tone,
                servicing=item.servicing_name or "Unassigned",
                premium=item.premium or "—",
                status_key=item.status,
                bucket=bucket,
                bitrix_deal_href=deal_url(bitrix_portal_url, item.bitrix_deal_id),
                updated_label=business_time.eastern_date(item.updated_at).strftime("%m/%d/%Y"),
            )
        )
    groups = tuple(
        LedgerGroupView(key=key, label=label, rows=members)
        for key, label in _LEDGER_GROUPS
        if (members := tuple(row for row in rows if row.bucket == key))
    )

    def href(**overrides) -> str:
        values = {
            "query": query.query,
            "status": query.status,
            "sort": query.sort,
            "grouped": grouped,
            "policy_type": query.filters.policy_type,
        }
        values.update(overrides)
        return _ledger_href(**values)

    segment_counts = {
        "": counts.all,
        "active": counts.active,
        "expiring": counts.expiring,
        "future": counts.future,
        "inactive": counts.inactive,
        "canceled": counts.canceled,
    }
    segments = tuple(
        LedgerSegmentView(
            key=key,
            label=label,
            count=segment_counts[key],
            selected=query.status == key,
            href=href(status=key),
        )
        for key, label in _LEDGER_SEGMENTS
    )
    columns = tuple(
        replace(column, hint=_COLUMN_HINTS.get(column.key, ""))
        for column in ledger_columns(
            _LEDGER_COLUMNS,
            _shown_sort(query.sort, query.query),
            lambda sort: href(sort=sort),
            recent_first=_RECENT_FIRST,
        )
    )
    start_item = (result.page - 1) * result.page_size + 1 if rows else 0
    end_item = start_item + len(rows) - 1 if rows else 0
    if result.total_items == 0 and (query.query or query.filters.policy_type):
        empty_title = "No policies match this search"
        empty_message = "Try a policy number, insured name, VIN, or Additional Interest."
    elif result.total_items == 0 and query.status:
        empty_title = "No policies in this view"
        empty_message = "Choose another status to see more policies."
    elif result.total_items == 0:
        empty_title = "No policy records yet"
        empty_message = (
            "Policies will appear here after they are added through the production workflow."
        )
    else:
        empty_title = empty_message = None
    return PolicyLedgerView(
        rows=tuple(rows),
        groups=groups,
        grouped=grouped,
        group_toggle_href=href(grouped=not grouped),
        clear_type_href=href(policy_type=""),
        policy_type=query.filters.policy_type,
        segments=segments,
        columns=columns,
        query=query.query,
        status=query.status,
        sort=query.sort,
        page=result.page,
        total_pages=result.total_pages,
        total_items=result.total_items,
        start_item=start_item,
        end_item=end_item,
        previous_href=href(page=result.page - 1) if result.has_previous else None,
        next_href=href(page=result.page + 1) if result.has_next else None,
        empty_title=empty_title,
        empty_message=empty_message,
        has_filters=bool(query.query or query.status or query.filters.policy_type),
    )


def _coverage_display_name(coverage: CoverageSummary) -> str:
    code = (coverage.code or "").strip().upper()
    registered = COVERAGE_REGISTRY.get(code)
    if registered:
        return str(registered["display_name"])
    raw = coverage.name or coverage.code or "Coverage"
    return raw.replace("_", " ").title() if raw.isupper() else raw


def _coverage_limit_label(coverage: CoverageSummary) -> str:
    if coverage.per_person is not None and coverage.per_accident is not None:
        return f"{format_currency(coverage.per_person)} / {format_currency(coverage.per_accident)}"
    for value in (
        coverage.combined_single_limit,
        coverage.per_occurrence,
        coverage.per_accident,
        coverage.per_person,
        coverage.aggregate,
    ):
        if value is not None:
            return format_currency(value)
    return coverage.descriptor or "—"


def present_policy_preview(
    policy: PolicyDetail, *, bitrix_portal_url: str = "", assign_back_href: str = ""
) -> PolicyPreviewView:
    ordered = sorted(
        policy.coverages,
        key=lambda coverage: coverage_display_order(
            {"coverage_code": coverage.code or "", "vehicle_vin": coverage.vehicle_vin or ""}
        ),
    )
    return PolicyPreviewView(
        policy_id=policy.id,
        status_key=policy.status,
        status_label=_status_label(policy.status),
        term=f"{_slash_date(policy.effective_date)} – {_slash_date(policy.expiration_date)}",
        carrier=policy.carrier_name or policy.underwriter_name or "Not recorded",
        naic=policy.naic_number or "—",
        premium=policy.premium or "—",
        address=policy.address or "—",
        coverages=tuple(
            PolicyPreviewCoverageView(
                name=_coverage_display_name(coverage),
                limit=_coverage_limit_label(coverage),
                deductible=(
                    format_currency(coverage.deductible) if coverage.deductible is not None else "—"
                ),
            )
            for coverage in ordered[:_LEDGER_PREVIEW_LIMIT]
        ),
        coverage_total=len(policy.coverages),
        vehicles=tuple(
            PolicyPreviewVehicleView(
                label=" ".join(
                    str(part) for part in (vehicle.year, vehicle.make, vehicle.model) if part
                )
                or "Vehicle",
                vin=vehicle.vin or "",
                vehicle_type=vehicle.vehicle_type or "",
            )
            for vehicle in policy.vehicles[:_LEDGER_PREVIEW_LIMIT]
        ),
        vehicle_total=len(policy.vehicles),
        interests=tuple(
            PolicyPreviewInterestView(
                name=interest.name, interest_type=interest.interest_type or "Interest"
            )
            for interest in policy.additional_interests[:_LEDGER_PREVIEW_LIMIT]
        ),
        interest_total=len(policy.additional_interests),
        create_coi_href=f"/coi/create?policy_id={policy.id}",
        detail_href=f"/database/policies/{policy.id}",
        bitrix=_present_policy_bitrix(policy, bitrix_portal_url),
        assign_href=(
            f"{ASSIGNMENT_QUEUE_PATH}/{policy.id}"
            + (f"?{urlencode({'back': assign_back_href})}" if assign_back_href else "")
            if policy.servicing_contact is None
            else ""
        ),
    )


def present_customer_assignment(
    context: CustomerAssignmentContext,
    *,
    back_href: str,
    idempotency_key: str,
    customer_candidates: tuple[AssignmentCandidate, ...] = (),
    account_candidates: tuple[AssignmentCandidate, ...] = (),
    customer_query: str = "",
    account_query: str = "",
    selected_customer_id: str = "",
    selected_account_id: str = "",
    create_first_name: str = "",
    create_last_name: str = "",
    create_separate_account: bool = False,
    message: str | None = None,
    message_tone: str = "danger",
    errors: dict[str, str] | None = None,
) -> CustomerAssignmentView:
    return CustomerAssignmentView(
        policy_id=context.policy_id,
        version=context.version,
        policy_number=context.policy_number or "No policy number",
        named_insured=context.named_insured,
        account_id=context.account_id,
        account_display_name=context.account_display_name or "No commercial account linked",
        back_href=back_href,
        form_action=f"/database/needs-customer-assignment/{context.policy_id}",
        idempotency_key=idempotency_key,
        customer_candidates=tuple(
            AssignmentCandidateView(
                id=item.id,
                label=item.label,
                secondary=item.secondary or f"Customer #{item.id}",
                select_value=str(item.id),
            )
            for item in customer_candidates
        ),
        account_candidates=tuple(
            AssignmentCandidateView(
                id=item.id,
                label=item.label,
                secondary=item.secondary or f"Account #{item.id}",
                select_value=str(item.id),
            )
            for item in account_candidates
        ),
        customer_query=customer_query,
        account_query=account_query,
        selected_customer_id=selected_customer_id,
        selected_account_id=selected_account_id
        or (str(context.account_id) if context.account_id is not None else ""),
        create_first_name=create_first_name,
        create_last_name=create_last_name,
        create_separate_account=create_separate_account,
        message=message,
        message_tone=message_tone,
        errors=errors or {},
    )


@dataclass(frozen=True)
class AssignmentGroupPolicyView:
    id: int
    policy_number: str
    policy_type: str
    term: str
    carrier: str = ""


@dataclass(frozen=True)
class AssignmentGroupView:
    group_key: str
    display_name: str
    account_id: int | None
    policy_count: int
    policies: tuple[AssignmentGroupPolicyView, ...]
    detail_href: str
    # "Account #12", or why policies without an account were grouped.
    basis_label: str = ""
    # A few policy numbers for the collapsed row, e.g. "CA-1 · CA-2 · +3 more".
    policy_numbers_label: str = ""
    carriers_label: str = ""


_GROUP_NUMBERS_SHOWN = 3


def _carriers_label(carriers: list[str]) -> str:
    if not carriers:
        return "Not recorded"
    if len(carriers) == 1:
        return carriers[0]
    return f"{len(carriers)} carriers"


def present_assignment_groups(
    groups: tuple[AssignmentGroup, ...],
) -> tuple[AssignmentGroupView, ...]:
    views = []
    for group in groups:
        numbers = [p.policy_number or "No policy number" for p in group.policies]
        shown = " · ".join(numbers[:_GROUP_NUMBERS_SHOWN])
        if len(numbers) > _GROUP_NUMBERS_SHOWN:
            shown += f" · +{len(numbers) - _GROUP_NUMBERS_SHOWN} more"
        carriers = sorted(
            {p.carrier_name or p.underwriter_name for p in group.policies} - {None, ""}
        )
        views.append(
            AssignmentGroupView(
                group_key=group.group_key,
                display_name=group.display_name,
                account_id=group.account_id,
                policy_count=group.policy_count,
                policies=tuple(
                    AssignmentGroupPolicyView(
                        id=p.id,
                        policy_number=p.policy_number or "No policy number",
                        policy_type=format_policy_type_label(p.policy_type),
                        term=f"{_date_label(p.effective_date)} – {_date_label(p.expiration_date)}",
                        carrier=p.carrier_name or p.underwriter_name or "Not recorded",
                    )
                    for p in group.policies
                ),
                detail_href=f"{ASSIGNMENT_QUEUE_PATH}/group/{group.group_key}",
                basis_label=(
                    f"Account #{group.account_id}"
                    if group.account_id is not None
                    else "Same insured name"
                ),
                policy_numbers_label=shown,
                carriers_label=_carriers_label(carriers),
            )
        )
    return tuple(views)


ASSIGNMENT_DEFAULT_SORT = POLICY_DEFAULT_SORT
_ASSIGNMENT_SEGMENTS = (
    ("", "All"),
    ("bitrix", "Bitrix contact to review"),
    ("no_deal", "No Bitrix deal"),
)
# (column key, label, sort field or None, alignment)
_ASSIGNMENT_COLUMNS = (
    ("policy", "Policy", "policy_number", "left"),
    ("insured", "Insured", "insured_name", "left"),
    ("carrier", "Carrier", "carrier", "left"),
    ("expires", "Expires", "expiration", "left"),
    ("reason", "Why it's here", None, "left"),
    ("updated", "Updated", "updated", "left"),
)


def assignment_queue_href(
    *, query: str = "", reason: str = "", sort: str = ASSIGNMENT_DEFAULT_SORT, page: int = 1
) -> str:
    params = {
        "query": query,
        "reason": reason,
        "sort": sort if sort != ASSIGNMENT_DEFAULT_SORT else "",
        "page": page if page != 1 else "",
    }
    encoded = urlencode({key: value for key, value in params.items() if value != ""})
    return ASSIGNMENT_QUEUE_PATH + (f"?{encoded}" if encoded else "")


@dataclass(frozen=True)
class AssignmentLedgerRowView:
    id: int
    assign_href: str
    preview_href: str
    policy_number: str
    insured_name: str
    policy_type: str
    carrier: str
    expires_label: str
    relative_label: str
    tone: str
    has_bitrix_deal: bool
    bitrix_deal_href: str
    updated_label: str


@dataclass(frozen=True)
class AssignmentLedgerView:
    rows: tuple[AssignmentLedgerRowView, ...]
    segments: tuple[LedgerSegmentView, ...]
    columns: tuple[LedgerColumnView, ...]
    query: str
    reason: str
    sort: str
    page: int
    total_pages: int
    total_items: int
    start_item: int
    end_item: int
    previous_href: str | None
    next_href: str | None
    empty_title: str | None
    empty_message: str | None
    has_filters: bool
    href: str


def present_assignment_ledger(
    result: PageResult[PolicySummary],
    query: PolicySearchQuery,
    counts: AssignmentReasonCounts,
    *,
    reason: str = "",
    today: date | None = None,
    bitrix_portal_url: str = "",
) -> AssignmentLedgerView:
    today = today or business_time.today()
    rows = []
    for item in result.items:
        relative, tone, _ = ledger_timing(item, today)
        rows.append(
            AssignmentLedgerRowView(
                id=item.id,
                assign_href=f"{ASSIGNMENT_QUEUE_PATH}/{item.id}",
                preview_href=f"/database/policies/{item.id}/preview",
                policy_number=item.policy_number or "No policy number",
                insured_name=item.insured_name,
                policy_type=format_policy_type_label(item.policy_type),
                carrier=item.carrier_name or item.underwriter_name or "Not recorded",
                expires_label=(
                    item.expiration_date.strftime("%m/%d/%Y") if item.expiration_date else "—"
                ),
                relative_label=relative,
                tone=tone,
                has_bitrix_deal=bool(item.bitrix_deal_id),
                bitrix_deal_href=deal_url(bitrix_portal_url, item.bitrix_deal_id),
                updated_label=business_time.eastern_date(item.updated_at).strftime("%m/%d/%Y"),
            )
        )

    def href(**overrides) -> str:
        values = {"query": query.query, "reason": reason, "sort": query.sort}
        values.update(overrides)
        return assignment_queue_href(**values)

    segment_counts = {"": counts.all, "bitrix": counts.bitrix, "no_deal": counts.no_deal}
    segments = tuple(
        LedgerSegmentView(
            key=key,
            label=label,
            count=segment_counts[key],
            selected=reason == key,
            href=href(reason=key),
        )
        for key, label in _ASSIGNMENT_SEGMENTS
    )
    start_item = (result.page - 1) * result.page_size + 1 if rows else 0
    end_item = start_item + len(rows) - 1 if rows else 0
    if result.total_items == 0 and query.query:
        empty_title = "No queued policies match this search"
        empty_message = "Try a policy number, insured name, VIN, or carrier."
    elif result.total_items == 0 and reason:
        empty_title = "No policies in this view"
        empty_message = "Choose another filter to see the rest of the queue."
    elif result.total_items == 0:
        empty_title = "No policies need customer assignment"
        empty_message = (
            "Every active policy has a servicing person. "
            "New ones appear here when they are saved without one."
        )
    else:
        empty_title = empty_message = None
    return AssignmentLedgerView(
        rows=tuple(rows),
        segments=segments,
        columns=ledger_columns(
            _ASSIGNMENT_COLUMNS,
            _shown_sort(query.sort, query.query),
            lambda sort: href(sort=sort),
            recent_first=_RECENT_FIRST,
        ),
        query=query.query,
        reason=reason,
        sort=query.sort,
        page=result.page,
        total_pages=result.total_pages,
        total_items=result.total_items,
        start_item=start_item,
        end_item=end_item,
        previous_href=href(page=result.page - 1) if result.has_previous else None,
        next_href=href(page=result.page + 1) if result.has_next else None,
        empty_title=empty_title,
        empty_message=empty_message,
        has_filters=bool(query.query or reason),
        href=href(page=result.page),
    )


def present_customer_detail(
    customer: CustomerDetail,
    *,
    back_href: str,
    list_query: str = "",
    identity_message: str | None = None,
    identity_message_tone: str = "neutral",
    identity_errors: dict[str, str] | None = None,
    personal_name_value: str = "",
    entity_name_value: str = "",
    entity_type_value: str = "business",
    can_compose: bool = False,
    identity_action: str = "",
    today: date | None = None,
) -> CustomerDetailView:
    today = today or business_time.today()
    entities = tuple(
        CustomerEntityView(
            name=entity.name,
            type_label=(entity.entity_type or "Unclassified").replace("_", " ").title(),
            metadata=" · ".join(
                value
                for value in (
                    "Primary" if entity.is_primary else None,
                    entity.source.title() if entity.source else None,
                )
                if value
            )
            or "Alternate identity",
        )
        for entity in customer.entities
    )
    aliases = tuple(
        CustomerEntityView(
            name=alias.text,
            type_label=alias.alias_type.replace("_", " ").title(),
            metadata="Primary alias" if alias.is_primary else "Party alias",
        )
        for alias in customer.aliases
    )
    policy_rows = []
    for policy in customer.policies:
        relative, tone, _bucket = ledger_timing(policy, today)
        active = policy.status == "active"
        policy_rows.append(
            CustomerPolicyView(
                detail_href=f"/database/policies/{policy.id}",
                policy_number=policy.policy_number,
                policy_type=format_policy_type_label(policy.policy_type),
                carrier=policy.carrier_name or "Carrier not recorded",
                term=f"{_date_label(policy.effective_date)} – {_date_label(policy.expiration_date)}",
                status_key=policy.status,
                status_label=_status_label(policy.status),
                insured=policy.insured_name or "",
                effective_label=_slash_date(policy.effective_date),
                expiration_label=_slash_date(policy.expiration_date),
                relative_label=relative,
                relative_tone=tone,
                premium=policy.premium or "",
                is_active=active,
                create_coi_href=(
                    f"/coi/create?policy_id={policy.id}" if active and can_compose else ""
                ),
            )
        )
    policies = tuple(policy_rows)
    active_policies = [policy for policy in customer.policies if policy.status == "active"]
    premium_total, premium_missing = _premium_total(active_policies)
    upcoming = sorted(
        (
            policy
            for policy in active_policies
            if policy.expiration_date and policy.expiration_date >= today
        ),
        key=lambda policy: policy.expiration_date,
    )
    next_relative, next_tone = "", "none"
    if upcoming:
        next_relative, next_tone, _bucket = ledger_timing(upcoming[0], today)
    if customer.needs_real_name_entry:
        status_key, status_label = "review", "Name review needed"
    elif customer.is_orphan:
        status_key, status_label = "expired", "No policies"
    else:
        status_key, status_label = "active", "Active"
    other_names = [
        entity.name
        for entity in customer.entities
        if entity.name.strip().lower() != customer.full_name.strip().lower()
    ]
    also_known_as = ", ".join(other_names[:3])
    if len(other_names) > 3:
        also_known_as += f" +{len(other_names) - 3} more"
    account_detail = "No account linked"
    if customer.account_name:
        account_detail = (
            " · ".join(
                value
                for value in (
                    customer.account_type.replace("_", " ").title()
                    if customer.account_type
                    else None,
                    customer.account_status.replace("_", " ").title()
                    if customer.account_status
                    else None,
                )
                if value
            )
            or "Account linked"
        )
    party_detail = "No party linked"
    if customer.party_name:
        party_detail = (
            " · ".join(
                value
                for value in (
                    customer.party_type.replace("_", " ").title() if customer.party_type else None,
                    customer.party_status.replace("_", " ").title()
                    if customer.party_status
                    else None,
                )
                if value
            )
            or "Party linked"
        )
    is_organization = (customer.party_type or "").lower() == "organization" or is_organization_name(
        customer.full_name
    )
    query_suffix = f"?{list_query}" if list_query else ""
    return CustomerDetailView(
        id=customer.id,
        full_name=customer.full_name,
        email=customer.primary_email or "",
        phone=customer.primary_phone or "",
        created_label=_datetime_label(customer.created_at)
        if customer.created_at
        else "Not recorded",
        needs_real_name_entry=customer.needs_real_name_entry,
        version=int(customer.version or 1),
        show_personal_name_repair=bool(customer.needs_real_name_entry) and not is_organization,
        account_name=customer.account_name or "No account linked",
        account_detail=account_detail,
        party_name=customer.party_name or "No party linked",
        party_detail=party_detail,
        entities=entities,
        aliases=aliases,
        policies=policies,
        is_orphan=customer.is_orphan,
        back_href=back_href,
        personal_name_action=f"/database/customers/{customer.id}/personal-name{query_suffix}",
        entities_action=f"/database/customers/{customer.id}/entities{query_suffix}",
        entity_type_options=(
            ("business", "Business"),
            ("dba", "DBA"),
            ("maiden_name", "Maiden name"),
            ("personal", "Personal"),
        ),
        identity_message=identity_message,
        identity_message_tone=identity_message_tone,
        identity_errors=identity_errors or {},
        personal_name_value=personal_name_value,
        entity_name_value=entity_name_value,
        entity_type_value=entity_type_value or "business",
        identity_action=identity_action,
        initials=_initials(customer.full_name),
        status_key=status_key,
        status_label=status_label,
        also_known_as=also_known_as,
        active_count=len(active_policies),
        premium_total=premium_total,
        premium_missing=premium_missing,
        next_expiration_label=_slash_date(upcoming[0].expiration_date) if upcoming else "",
        next_expiration_relative=next_relative,
        next_expiration_tone=next_tone,
        certificates_last_year=customer.certificates_last_year,
        certificate_count=customer.certificate_count,
        since_label=(
            business_time.eastern_date(customer.created_at).strftime("%m/%d/%Y")
            if customer.created_at
            else ""
        ),
        recent_certificates=present_certificates(customer.recent_certificates),
    )


def present_certificates(certificates):
    return tuple(
        CustomerCertificateView(
            issued_label=business_time.eastern_date(certificate.issued_at).strftime("%m/%d/%Y"),
            holder=certificate.holder_name,
            policies=tuple(
                (number, f"/database/policies/{pid}" if pid else "")
                for pid, number in certificate.policies
            ),
            delivery_label=_DELIVERY_LABELS.get(
                certificate.delivery_channel,
                certificate.delivery_channel.replace("_", " ").capitalize(),
            ),
            actor=certificate.actor_email or "",
        )
        for certificate in certificates
    )


_DELIVERY_LABELS = {
    "single_pdf": "PDF download",
    "bulk_zip": "ZIP download",
    "gmail_draft": "Gmail draft",
    "bulk_gmail_draft": "Gmail draft (bulk)",
}


def _initials(name: str) -> str:
    words = re.findall(r"[A-Za-z0-9]+", name or "")
    if not words:
        return "?"
    if len(words) == 1:
        return words[0][:2].upper()
    return (words[0][0] + words[1][0]).upper()


def _premium_total(policies) -> tuple[str, int]:
    """Sum USD premiums; return the total and how many were left out.

    Uses the stored amount, or for older records the premium text read by the
    same parser that sets the stored amount on save. A premium that does not
    parse, or is in another currency, is left out and counted, so the total
    never mixes currencies or guesses.
    """
    total = Decimal(0)
    summed = 0
    for policy in policies:
        amount_text, currency = policy.premium_amount, policy.premium_currency
        if not amount_text and policy.premium:
            amount_text, currency = parse_premium_parts(policy.premium)
        currency = (currency or "USD").upper()
        try:
            amount = Decimal(str(amount_text)) if amount_text else None
        except InvalidOperation:
            amount = None
        if amount is None or currency != "USD" or not amount.is_finite():
            continue
        total += amount
        summed += 1
    missing = len(policies) - summed
    if not summed:
        return "", missing
    text = f"${total:,.2f}"
    return (text.removesuffix(".00")), missing


def _policy_back_query(back_href: str) -> str:
    return urlencode({"back": back_href}) if back_href != "/database/policies" else ""


def present_policy_detail(
    policy: PolicyDetail,
    *,
    back_href: str = "/database/policies",
    notice: str | None = None,
    notice_tone: str = "success",
    bitrix_portal_url: str = "",
    can_edit: bool = False,
    can_compose_no_loss: bool = False,
    can_compose_cancellation: bool = False,
    today: date | None = None,
) -> PolicyDetailView:
    if back_href.startswith("/policies/process/jobs/") and back_href.endswith("/review"):
        back_label = "Review"
    else:
        back_label = "Policies"
    back_query = _policy_back_query(back_href)
    relative, tone, _bucket = ledger_timing(policy, today or business_time.today())
    return PolicyDetailView(
        policy=policy,
        status_label=_status_label(policy.status),
        term=f"{_date_label(policy.effective_date)} – {_date_label(policy.expiration_date)}",
        updated_back_href=back_href,
        updated_back_label=back_label,
        history_href=f"/database/policies/{policy.id}/history"
        + (f"?{back_query}" if back_query else ""),
        editors={
            "details": present_policy_editor(policy),
            "coverages": present_coverage_editor(policy),
            "vehicles": present_vehicle_editor(policy),
            "drivers": present_driver_editor(policy),
            "interests": present_interest_editor(policy),
        },
        policy_type_label=format_policy_type_label(policy.policy_type),
        notice=notice,
        notice_tone=notice_tone,
        bitrix=_present_policy_bitrix(policy, bitrix_portal_url),
        servicing_contact=_present_servicing_contact(policy),
        assignment_href=f"/database/needs-customer-assignment/{policy.id}",
        can_edit=can_edit,
        no_loss_href=f"/no-loss/create?policy_id={policy.id}" if can_compose_no_loss else "",
        cancellation_href=(
            f"/cancellation/create?policy_id={policy.id}" if can_compose_cancellation else ""
        ),
        initial=(policy.insured_name or "?").strip()[:1].upper() or "?",
        effective_label=_slash_date(policy.effective_date),
        expiration_label=_slash_date(policy.expiration_date),
        relative_label=relative,
        relative_tone=tone,
        fields=_policy_fields(policy),
        coverage_rows=_policy_coverage_rows(policy),
        vehicle_rows=tuple(
            PolicyVehicleRowView(
                year=str(vehicle.year or ""),
                make_model=" ".join(part for part in (vehicle.make, vehicle.model) if part),
                vin=vehicle.vin or "",
                vehicle_type=vehicle.vehicle_type or "",
            )
            for vehicle in policy.vehicles
        ),
        driver_rows=tuple(
            PolicyDriverRowView(
                name=driver.full_name,
                license_number=driver.license_number or "",
                is_excluded=driver.is_excluded,
            )
            for driver in policy.drivers
        ),
        interest_rows=tuple(
            PolicyInterestRowView(
                name=interest.name,
                interest_type=interest.interest_type or "",
                address=interest.address or "",
            )
            for interest in policy.additional_interests
        ),
        gl_details=_present_policy_gl_details(policy),
        hide_empty_auto_schedules=(
            str(policy.policy_type or "").strip().lower() == "general_liability"
        ),
    )


_GL_TRIGGER_LABELS = {
    "occurrence": "Occurrence",
    "claims_made": "Claims-Made",
    "unknown": "Unknown",
}
_GL_AGGREGATE_LABELS = {
    "policy": "Policy",
    "project": "Project",
    "location": "Location",
    "other": "Other",
    "unknown": "Unknown",
}
_GL_DEDUCTIBLE_TYPE_LABELS = {
    "deductible": "Deductible",
    "sir": "Self-Insured Retention (SIR)",
    "none": "None",
    "unknown": "Unknown",
}
_GL_DEDUCTIBLE_BASIS_LABELS = {
    "per_occurrence": "Per Occurrence",
    "per_claim": "Per Claim",
    "unknown": "Unknown",
}
_GL_ENDORSEMENT_LABELS = (
    ("additional_insured_ongoing_ops", "Additional Insured (Ongoing Ops)"),
    ("additional_insured_completed_ops", "Additional Insured (Completed Ops)"),
    ("primary_and_noncontributory", "Primary & Noncontributory"),
    ("waiver_of_subrogation", "Waiver of Subrogation"),
    ("per_project_aggregate", "Per-Project Aggregate"),
    ("per_location_aggregate", "Per-Location Aggregate"),
)


def _present_policy_gl_details(policy: PolicyDetail) -> PolicyGlDetailsView | None:
    extensions = policy.product_extensions or {}
    has_gl_ext = any(
        isinstance(key, str) and key.startswith("general_liability.") for key in extensions
    )
    if str(policy.policy_type or "").strip().lower() != "general_liability" and not has_gl_ext:
        return None

    def _ext_str(name: str) -> str:
        val = extensions.get(f"general_liability.{name}")
        return "" if val is None else str(val).strip()

    trigger_raw = _ext_str("coverage_trigger").lower()
    coverage_trigger = _GL_TRIGGER_LABELS.get(trigger_raw, trigger_raw.replace("_", " ").title())
    retroactive_date = _ext_str("retroactive_date")

    agg_raw = _ext_str("aggregate_applies_per").lower()
    agg_label = _GL_AGGREGATE_LABELS.get(agg_raw, agg_raw.replace("_", " ").title())
    agg_other = _ext_str("aggregate_applies_other_text")
    if agg_raw == "other" and agg_other:
        aggregate_applies_per = f"Other ({agg_other})"
    else:
        aggregate_applies_per = agg_label

    ded_type_raw = _ext_str("deductible_or_sir_type").lower()
    ded_type_label = _GL_DEDUCTIBLE_TYPE_LABELS.get(
        ded_type_raw, ded_type_raw.replace("_", " ").title()
    )
    ded_amount_raw = extensions.get("general_liability.deductible_or_sir_amount")
    ded_amount_label = ""
    if isinstance(ded_amount_raw, int) and not isinstance(ded_amount_raw, bool):
        ded_amount_label = format_currency(ded_amount_raw)
    elif ded_amount_raw is not None and str(ded_amount_raw).strip().isdigit():
        ded_amount_label = format_currency(int(str(ded_amount_raw).strip()))
    ded_basis_raw = _ext_str("deductible_or_sir_basis").lower()
    ded_basis_label = _GL_DEDUCTIBLE_BASIS_LABELS.get(
        ded_basis_raw, ded_basis_raw.replace("_", " ").title()
    )
    ded_parts = [part for part in (ded_type_label, ded_amount_label, ded_basis_label) if part]
    deductible_or_sir = " · ".join(ded_parts)

    raw_endorsements = extensions.get("general_liability.endorsements")
    endorsement_map = raw_endorsements if isinstance(raw_endorsements, dict) else {}
    endorsement_labels = tuple(
        label for key, label in _GL_ENDORSEMENT_LABELS if endorsement_map.get(key) is True
    )
    raw_forms = endorsement_map.get("form_numbers")
    form_numbers = (
        tuple(str(item).strip() for item in raw_forms if str(item or "").strip())
        if isinstance(raw_forms, (list, tuple))
        else ()
    )

    raw_classes = extensions.get("general_liability.classifications")
    classifications = []
    if isinstance(raw_classes, (list, tuple)):
        for row in raw_classes:
            if not isinstance(row, dict):
                continue
            classifications.append(
                PolicyGlClassificationRowView(
                    class_code=str(row.get("class_code") or "").strip(),
                    description=str(row.get("description") or "").strip(),
                    premium_basis=str(row.get("premium_basis") or "").strip(),
                    exposure=str(row.get("exposure") or "").strip(),
                    location_number=str(row.get("location_number") or "").strip(),
                )
            )

    has_details = bool(
        coverage_trigger
        or retroactive_date
        or aggregate_applies_per
        or deductible_or_sir
        or endorsement_labels
        or form_numbers
        or classifications
    )
    return PolicyGlDetailsView(
        coverage_trigger=coverage_trigger,
        retroactive_date=retroactive_date,
        aggregate_applies_per=aggregate_applies_per,
        deductible_or_sir=deductible_or_sir,
        endorsements=endorsement_labels,
        form_numbers=form_numbers,
        classifications=tuple(classifications),
        has_details=has_details,
    )


def _slash_date(value: date | None) -> str:
    return value.strftime("%m/%d/%Y") if value else "—"


def _policy_fields(policy: PolicyDetail) -> tuple[PolicyFieldView, ...]:
    """The Policy details grid, in the order of its editor cells."""
    state_zip = " · ".join(part for part in (policy.insured_state_code, policy.insured_zip) if part)
    return tuple(
        PolicyFieldView(label, value or "")
        for label, value in (
            ("Insured name", policy.insured_name),
            ("Business name", policy.business_name),
            ("Carrier", policy.carrier_name),
            ("Underwriter", policy.underwriter_name),
            ("NAIC number", policy.naic_number),
            ("Premium", policy.premium),
            ("Effective date", policy.effective_date and _slash_date(policy.effective_date)),
            ("Expiration date", policy.expiration_date and _slash_date(policy.expiration_date)),
            ("Financial responsibility", policy.financial_responsibility_name),
            ("Address", policy.insured_address),
            ("City", policy.insured_city),
            ("State · ZIP", state_zip),
        )
    )


def _policy_coverage_rows(policy: PolicyDetail) -> tuple[PolicyCoverageRowView, ...]:
    vehicles = {
        (vehicle.vin or "").upper(): " ".join(
            str(part) for part in (vehicle.year, vehicle.make, vehicle.model) if part
        )
        for vehicle in policy.vehicles
        if vehicle.vin
    }
    ordered = sorted(
        policy.coverages,
        key=lambda coverage: coverage_display_order(
            {"coverage_code": coverage.code or "", "vehicle_vin": coverage.vehicle_vin or ""}
        ),
    )
    rows = []
    for coverage in ordered:
        vin = (coverage.vehicle_vin or "").upper()
        scope = ""
        if vin:
            scope = f"{vehicles.get(vin) or 'Vehicle'} · VIN …{vin[-6:]}"
        rows.append(
            PolicyCoverageRowView(
                name=_coverage_display_name(coverage),
                scope=scope,
                limit=_coverage_limit_label(coverage),
                deductible=(
                    format_currency(coverage.deductible) if coverage.deductible is not None else "—"
                ),
            )
        )
    return tuple(rows)


def _tel_href(value: str) -> str:
    digits = "".join(ch for ch in value if ch.isdigit() or ch == "+")
    return f"tel:{digits}" if digits else ""


def _present_servicing_contact(policy: PolicyDetail) -> ServicingContactView | None:
    return present_servicing_contact(policy.servicing_contact)


def present_servicing_contact(
    contact: ServicingContactSummary | None,
) -> ServicingContactView | None:
    if contact is None:
        return None
    phone = contact.phone or ""
    email = contact.email or ""
    shown = {("phone", phone), ("email", email)}
    return ServicingContactView(
        name=contact.name or "Unnamed contact",
        customer_href=(f"/database/customers/{contact.customer_id}" if contact.customer_id else ""),
        phone=phone,
        phone_href=_tel_href(phone) if phone else "",
        email=email,
        email_href=f"mailto:{email}" if email else "",
        other_points=tuple(
            ContactPointView(
                kind_label="Phone" if point.kind == "phone" else "Email",
                value=point.value,
                href=_tel_href(point.value) if point.kind == "phone" else f"mailto:{point.value}",
                label=(point.label or "").capitalize(),
                source_label="from Bitrix" if point.source == "bitrix" else "",
            )
            for point in contact.points
            if (point.kind, point.value) not in shown
        ),
    )


def _present_policy_bitrix(policy: PolicyDetail, portal_url: str) -> PolicyBitrixView | None:
    if not policy.bitrix_deal_id:
        return None
    return PolicyBitrixView(
        deal_href=deal_url(portal_url, policy.bitrix_deal_id),
        contact_email=policy.bitrix_contact_email or "",
        sales_manager=policy.bitrix_sales_manager_name or "",
        responsible_agent=policy.bitrix_responsible_agent_name or "",
        synced_label=_datetime_label(policy.bitrix_synced_at) if policy.bitrix_synced_at else "",
    )


def present_policy_editor(
    policy: PolicyDetail,
    *,
    values: dict[str, str] | None = None,
    errors: dict[str, str] | None = None,
    message: str | None = None,
) -> PolicyEditorView:
    canonical = {
        "insured_name": policy.insured_name,
        "business_name": policy.business_name or "",
        "carrier_name": policy.carrier_name or "",
        "underwriter_name": policy.underwriter_name or "",
        "naic_number": policy.naic_number or "",
        "effective_date": policy.effective_date.isoformat() if policy.effective_date else "",
        "expiration_date": policy.expiration_date.isoformat() if policy.expiration_date else "",
        "premium": policy.premium or "",
        "financial_responsibility_name": policy.financial_responsibility_name or "",
        "insured_address": policy.insured_address or "",
        "insured_city": policy.insured_city or "",
        "insured_state_code": policy.insured_state_code or "",
        "insured_zip": policy.insured_zip or "",
    }
    return PolicyEditorView(
        policy_id=policy.id,
        policy_number=policy.policy_number,
        version=policy.version,
        values=values or canonical,
        errors=errors or {},
        message=message,
        cancel_href=f"/database/policies/{policy.id}/details",
        originals=canonical,
    )


def present_policy_history(
    result: PageResult[PolicyHistoryEntry],
    *,
    policy_id: int,
    selected_entry_key: str | None = None,
    back_href: str = "/database/policies",
) -> PolicyHistoryView:
    detail_href = f"/database/policies/{policy_id}"
    back_query = _policy_back_query(back_href)

    def history_href(page: int, entry: str = "") -> str:
        href = f"{detail_href}/history?page={page}"
        if entry:
            href += f"&entry={entry}"
        return f"{href}&{back_query}" if back_query else href

    rendered_entries: list[PolicyHistoryEntryView] = []
    for item in result.items:
        compact = item.display_kind == "bitrix_premium_sync"
        rendered_changes: list[PolicyHistoryChangeView] = []
        for change in item.changes:
            if item.event_type == "COI_INTEREST_ADDED" and change.field != "additional_interests":
                continue
            if history_values_equal(change.field, change.old_value, change.new_value):
                continue
            if change.field in COLLECTION_FIELDS:
                old_minimal, new_minimal = history_collection_delta_values(
                    change.field, change.old_value, change.new_value
                )
            else:
                old_minimal = history_minimal_value(change.field, change.old_value)
                new_minimal = history_minimal_value(change.field, change.new_value)
            if not hide_in_minimal(change.field) and old_minimal == new_minimal:
                continue
            rendered_changes.append(
                PolicyHistoryChangeView(
                    field=history_field_label(change.field),
                    old_value=old_minimal,
                    new_value=new_minimal,
                    old_raw=history_raw_value(change.old_value),
                    new_raw=history_raw_value(change.new_value),
                    show_in_minimal=not hide_in_minimal(change.field),
                )
            )
        # Deduplicate: deductible scalars are derived from the coverages collection.
        # When both appear they describe the same business change (e.g. Coverage ded $1000→$500
        # plus Coverage — Comprehensive Deductible $1000→$500). Keep the richer Coverage delta
        # with VIN context and suppress the scalar.
        if any(c.field == "coverages" for c in item.changes):
            scalar_labels = {
                history_field_label(f)
                for f in (
                    "comp_deductible",
                    "coll_deductible",
                    "cargo_deductible",
                    "reefer_deductible",
                )
            }
            rendered_changes = [rc for rc in rendered_changes if rc.field not in scalar_labels]
        changes = tuple(rendered_changes)
        has_minimal_changes = any(change.show_in_minimal for change in changes)
        entry_key = item.entry_key or f"legacy:{item.id}"
        rendered_entries.append(
            PolicyHistoryEntryView(
                id=item.id,
                href=history_href(result.page, entry_key),
                entry_key=entry_key,
                timestamp=business_time.format_datetime(item.timestamp),
                source=(
                    "Bitrix"
                    if compact
                    else (item.source or "Unknown source").replace("_", " ").title()
                ),
                event_type=(
                    "Bitrix Premium synchronized"
                    if compact
                    else history_event_label(item.event_type)
                ),
                version_label=f"History version {item.policy_version}",
                changes=changes,
                selected=bool(selected_entry_key) and entry_key == selected_entry_key,
                compact=compact,
                summary=("Premium data synchronized successfully." if compact else ""),
                details_label=(
                    f"View {len(changes)} premium field change{'s' if len(changes) != 1 else ''}"
                    if compact
                    else ""
                ),
                has_minimal_changes=has_minimal_changes,
            )
        )
    entries = tuple(rendered_entries)
    selected_entry = next((entry for entry in entries if entry.selected), None)
    if selected_entry is None and entries:
        selected_entry = replace(entries[0], selected=True)
        entries = tuple(
            selected_entry if entry.entry_key == selected_entry.entry_key else entry
            for entry in entries
        )
    return PolicyHistoryView(
        detail_href=f"{detail_href}?{back_query}" if back_query else detail_href,
        policy_id=policy_id,
        page=result.page,
        entries=entries,
        selected_entry=selected_entry,
        total_items=result.total_items,
        page_label=f"Page {result.page} of {max(1, result.total_pages)}",
        previous_href=history_href(result.page - 1) if result.has_previous else None,
        next_href=history_href(result.page + 1) if result.has_next else None,
    )


def present_vehicle_editor(
    policy: PolicyDetail,
    *,
    rows: list[dict[str, str]] | None = None,
    errors: dict[int, dict[str, str]] | None = None,
    message: str | None = None,
    collection_error: str | None = None,
) -> VehicleEditorView:
    if rows is None:
        rows = [
            {
                "year": str(vehicle.year or ""),
                "make": vehicle.make or "",
                "model": vehicle.model or "",
                "vin": vehicle.vin or "",
                "gvw": str(vehicle.gvw or ""),
                "type": vehicle.vehicle_type or "",
                "chassis": vehicle.chassis or "",
                "body": vehicle.body or "",
            }
            for vehicle in policy.vehicles
        ]
    return VehicleEditorView(
        policy_id=policy.id,
        version=policy.version,
        rows=tuple(
            _vehicle_editor_row(index, row, (errors or {}).get(index, {}))
            for index, row in enumerate(rows)
        ),
        message=message,
        collection_error=collection_error,
        cancel_href=f"/database/policies/{policy.id}/vehicles",
    )


def present_driver_editor(
    policy: PolicyDetail,
    *,
    rows: list[dict[str, str]] | None = None,
    errors: dict[int, dict[str, str]] | None = None,
    message: str | None = None,
    collection_error: str | None = None,
) -> DriverEditorView:
    if rows is None:
        rows = [
            {
                "full_name": driver.full_name,
                "license_number": driver.license_number or "",
                "is_excluded": "1" if driver.is_excluded else "",
            }
            for driver in policy.drivers
        ]
    return DriverEditorView(
        policy_id=policy.id,
        version=policy.version,
        rows=tuple(
            DriverEditorRowView(index=index, values=row, errors=(errors or {}).get(index, {}))
            for index, row in enumerate(rows)
        ),
        message=message,
        collection_error=collection_error,
        cancel_href=f"/database/policies/{policy.id}/drivers",
    )


def present_coverage_editor(
    policy: PolicyDetail,
    *,
    rows: list[dict[str, str]] | None = None,
    errors: dict[int, dict[str, str]] | None = None,
    message: str | None = None,
    collection_error: str | None = None,
) -> CoverageEditorView:
    if rows is None:
        # Amounts read like the table ("$1,000,000"); the parser reads that back
        # exactly. A stored 0 stays "$0" rather than turning blank on save.
        rows = [
            {
                "coverage_code": coverage.code or "",
                "vehicle_vin": coverage.vehicle_vin or "",
                "per_person": _money_input(coverage.per_person),
                "per_accident": _money_input(coverage.per_accident),
                "per_occurrence": _money_input(coverage.per_occurrence),
                "combined_single_limit": _money_input(coverage.combined_single_limit),
                "aggregate": _money_input(coverage.aggregate),
                "deductible": _money_input(coverage.deductible),
                "limit_descriptor": coverage.descriptor or "",
            }
            for coverage in policy.coverages
        ]
    return CoverageEditorView(
        policy_id=policy.id,
        version=policy.version,
        rows=tuple(
            _coverage_editor_row(index, row, (errors or {}).get(index, {}))
            for index, row in sorted(
                enumerate(rows), key=lambda item: coverage_display_order(item[1])
            )
        ),
        code_options=coverage_code_options(),
        vehicle_options=eligible_vehicle_options(policy.vehicles),
        message=message,
        collection_error=collection_error,
        cancel_href=f"/database/policies/{policy.id}/coverages",
        limit_shapes={code: coverage_limit_shape(code) for code in COVERAGE_REGISTRY},
    )


_LIMIT_FIELDS = (
    "per_person",
    "per_accident",
    "per_occurrence",
    "combined_single_limit",
    "aggregate",
    "limit_descriptor",
)
_COVERAGE_FIELD_LABELS = {
    "vehicle_vin": "Vehicle",
    "per_person": "Per person",
    "per_accident": "Per accident",
    "per_occurrence": "Per occurrence",
    "combined_single_limit": "CSL",
    "aggregate": "Aggregate",
    "limit_descriptor": "Descriptor",
    "deductible": "Deductible",
    "coverage_code": "Coverage",
}
_VEHICLE_MORE_FIELDS = (("gvw", "GVW pounds"), ("chassis", "Chassis"), ("body", "Body"))


def _money_input(value: int | None) -> str:
    return format_currency(value) if value is not None else ""


def coverage_limit_shape(code: str) -> tuple[str, ...]:
    """The limit field(s) a coverage type's Limit cell edits, from the ontology."""
    meta = COVERAGE_REGISTRY.get(code)
    if meta is None:
        return ("combined_single_limit",)
    structure = meta["limit_structure"]
    allowed = tuple(meta.get("allowed_limits") or ())
    if structure == "deductible_only":
        return ("limit_descriptor",)
    if structure == "split":
        return tuple(f for f in ("per_person", "per_accident") if f in allowed) or ("per_person",)
    if structure == "csl":
        return ("combined_single_limit",)
    if structure == "aggregate":
        return ("aggregate",)
    return ("per_occurrence",)


def _coverage_row_limit_fields(values: dict[str, str]) -> tuple[str, ...]:
    """The field(s) behind the row's Limit, matching what the read view shows."""
    filled = {field for field in _LIMIT_FIELDS if (values.get(field) or "").strip()}
    if {"per_person", "per_accident"} <= filled:
        return ("per_person", "per_accident")
    for field in ("combined_single_limit", "per_occurrence", "per_accident", "per_person"):
        if field in filled:
            return (field,)
    if "aggregate" in filled:
        return ("aggregate",)
    if "limit_descriptor" in filled:
        return ("limit_descriptor",)
    return coverage_limit_shape(values.get("coverage_code") or "")


def _more_hint(labels: list[str]) -> str:
    return ", ".join(labels[:2]) + (f" +{len(labels) - 2}" if len(labels) > 2 else "")


def _coverage_editor_row(
    index: int, values: dict[str, str], errors: dict[str, str]
) -> CoverageEditorRowView:
    limit_fields = _coverage_row_limit_fields(values)
    more_fields = ("vehicle_vin", *(f for f in _LIMIT_FIELDS if f not in limit_fields))
    vin = (values.get("vehicle_vin") or "").strip()
    set_labels = [
        _COVERAGE_FIELD_LABELS[field]
        for field in more_fields
        if field != "vehicle_vin" and (values.get(field) or "").strip()
    ]
    return CoverageEditorRowView(
        index=index,
        values=values,
        errors=errors,
        limit_fields=limit_fields,
        more_fields=more_fields,
        more_hint=_more_hint(set_labels),
        more_open=any(field in errors for field in more_fields),
        vehicle_hint=f"VIN …{vin[-6:].upper()}" if vin else "",
    )


def _vehicle_editor_row(
    index: int, values: dict[str, str], errors: dict[str, str]
) -> VehicleEditorRowView:
    set_labels = [
        label for field, label in _VEHICLE_MORE_FIELDS if (values.get(field) or "").strip()
    ]
    return VehicleEditorRowView(
        index=index,
        values=values,
        errors=errors,
        more_hint=_more_hint(set_labels),
        more_open=any(field in errors for field, _label in _VEHICLE_MORE_FIELDS),
    )


def present_interest_editor(
    policy: PolicyDetail,
    *,
    rows: list[dict[str, str]] | None = None,
    errors: dict[int, dict[str, str]] | None = None,
    message: str | None = None,
    collection_error: str | None = None,
) -> InterestEditorView:
    if rows is None:
        rows = [
            {
                "name": interest.name,
                "address": interest.address or "",
                "interest_type": interest.interest_type or "",
            }
            for interest in policy.additional_interests
        ]
    return InterestEditorView(
        policy_id=policy.id,
        version=policy.version,
        rows=tuple(
            InterestEditorRowView(index=index, values=row, errors=(errors or {}).get(index, {}))
            for index, row in enumerate(rows)
        ),
        type_options=interest_type_options(),
        message=message,
        collection_error=collection_error,
        cancel_href=f"/database/policies/{policy.id}/interests",
    )


def present_policy_delete_link(policy_id: int) -> PolicyDeleteLinkView:
    return PolicyDeleteLinkView(policy_id=policy_id)


def present_policy_delete(
    impact, *, message: str | None = None, confirmation: str = ""
) -> PolicyDeleteView:
    customer_messages = {
        "orphan_extraction_profile": "The extraction-only customer profile will also be removed if it is still orphaned.",
        "has_policies": "The customer will remain because it has other policies.",
        "manual_or_contact_data": "The customer will remain because it contains manual or contact data.",
        "no_customer": "This policy has no linked customer profile.",
        "missing_customer": "The linked customer profile is already unavailable.",
    }
    return PolicyDeleteView(
        policy_id=impact.policy_id,
        version=impact.version,
        policy_number=impact.policy_number,
        impact_rows=(
            ("Vehicles", impact.vehicles),
            ("Drivers", impact.drivers),
            ("Coverages", impact.coverages),
            ("Additional interests", impact.additional_interests),
            ("History entries", impact.history_entries),
            ("Endorsements", impact.endorsements),
            ("Policy relationships", impact.relationships),
            ("Premium snapshots", impact.premium_snapshots),
        ),
        retained_rows=(
            ("Documents", impact.documents),
            ("Extraction runs", impact.extraction_runs),
            ("COI email operations", impact.coi_email_operations),
        ),
        customer_message=customer_messages.get(
            impact.customer_cleanup_reason, "Customer cleanup will be recalculated during deletion."
        ),
        blocked=impact.inbound_replacements > 0,
        message=message,
        confirmation=confirmation,
        cancel_href=f"/database/policies/{impact.policy_id}",
    )


# --- Reports builder --------------------------------------------------------

REPORT_KINDS = ("expiring", "interests", "customers", "full", "search")
REPORT_PREVIEW_LIMIT = 12
_REPORT_KIND_COPY = {
    "expiring": ("Expiring policies", "Policies expiring inside a window.", "Sync"),
    "interests": (
        "Additional Interests",
        "One row per policy–interest relationship.",
        "Sync",
    ),
    "customers": (
        "Customer directory",
        "Every customer with policy counts.",
        "Background",
    ),
    "full": ("Full policy database", "All canonical policy records.", "Background"),
    "search": ("Search results", "Policies matching a search term.", "Background"),
}
_REPORT_JOB_KINDS = {
    "database.expiring_policies": "Expiring policies",
    "database.customer_directory": "Customer directory",
    "database.full_policy_database": "Full policy database",
    "database.search_results_all": "Search results",
    "database.additional_interests": "Additional Interests",
    "database.certificate_issuances": "Certificates issued",
}
_JOB_STATUS_TONES = {
    "queued": "info",
    "running": "info",
    "cancelling": "warning",
    "succeeded": "success",
    "failed": "danger",
    "ambiguous": "danger",
    "cancelled": "neutral",
}


@dataclass(frozen=True)
class ReportKindView:
    key: str
    label: str
    description: str
    mode: str
    selected: bool
    href: str


@dataclass(frozen=True)
class ReportActionView:
    """One POST form in the builder footer (a download or a job request)."""

    label: str
    action: str
    primary: bool
    fields: tuple[tuple[str, str], ...]
    background: bool = False


@dataclass(frozen=True)
class ReportBuilderView:
    kind: str
    title: str
    kinds: tuple[ReportKindView, ...]
    days: int
    window_options: tuple[int, ...]
    interest_name: str
    interest_type: str
    interest_type_options: tuple[str, ...]
    search_term: str
    row_count: int
    column_count: int
    note: str
    actions: tuple[ReportActionView, ...]
    columns: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    empty_message: str


@dataclass(frozen=True)
class RecentExportView:
    label: str
    report_format: str
    status_label: str
    tone: str
    when: str
    active: bool
    progress_label: str | None
    download_href: str | None
    retry_href: str | None
    cancel_href: str | None


def report_builder_href(
    kind: str,
    *,
    days: int = 30,
    interest_name: str = "",
    interest_type: str = "",
    search_term: str = "",
) -> str:
    params: dict[str, object] = {"report": kind}
    if kind == "expiring" and days != 30:
        params["days"] = days
    if kind == "interests":
        params.update({"interest_name": interest_name, "interest_type": interest_type})
    if kind == "search":
        params["q"] = search_term
    return "/database/reports?" + urlencode(
        {key: value for key, value in params.items() if value not in {"", None}}
    )


def _job_actions(
    path: str,
    *,
    idempotency_key: str,
    extra: tuple[tuple[str, str], ...] = (),
) -> tuple[ReportActionView, ...]:
    return (
        ReportActionView(
            label="Start export job",
            action=f"/database/reports/{path}/csv/jobs",
            primary=True,
            fields=extra + (("idempotency_key", f"{idempotency_key}-csv"),),
            background=True,
        ),
        ReportActionView(
            label="XLSX",
            action=f"/database/reports/{path}/xlsx/jobs",
            primary=False,
            fields=extra + (("idempotency_key", f"{idempotency_key}-xlsx"),),
            background=True,
        ),
    )


def _download_actions(
    csv_href: str,
    xlsx_href: str,
    fields: tuple[tuple[str, str], ...],
) -> tuple[ReportActionView, ...]:
    return (
        ReportActionView(label="Download CSV", action=csv_href, primary=True, fields=fields),
        ReportActionView(label="XLSX", action=xlsx_href, primary=False, fields=fields),
    )


def present_report_builder(
    kind: str,
    *,
    row_count: int,
    row_limit: int,
    preview: ReportPreview | None,
    jobs_enabled: bool,
    idempotency_key: str,
    days: int = 30,
    window_options: tuple[int, ...] = (30, 60, 90, 120),
    interest_name: str = "",
    interest_type: str = "",
    search_term: str = "",
) -> ReportBuilderView:
    title = _REPORT_KIND_COPY[kind][0]
    within_limit = row_count <= row_limit
    sync_note = f"Within the synchronous limit ({row_limit:,} rows). Downloads immediately."
    job_note = "Runs as a background job. It will appear under Recent exports."
    jobs_off_note = "Background report jobs are not enabled in this environment."
    actions: tuple[ReportActionView, ...] = ()
    if kind == "expiring":
        if within_limit:
            note = sync_note
            actions = _download_actions(
                f"/database/reports/expiring-policies/csv?days={days}",
                f"/database/reports/expiring-policies/xlsx?days={days}",
                (("days", str(days)),),
            )
        elif jobs_enabled:
            note = f"Above the synchronous limit ({row_limit:,} rows). {job_note}"
            actions = _job_actions(
                "expiring-policies",
                idempotency_key=idempotency_key,
                extra=(("days", str(days)),),
            )
        else:
            note = f"Above the synchronous limit ({row_limit:,} rows). {jobs_off_note}"
    elif kind == "interests":
        if within_limit:
            note = sync_note
            actions = _download_actions(
                "/database/reports/additional-interests/csv",
                "/database/reports/additional-interests/xlsx",
                (("interest_name", interest_name), ("interest_type", interest_type)),
            )
        else:
            note = (
                f"Above the synchronous limit ({row_limit:,} rows). "
                "Narrow the name or type filter to download."
            )
    elif kind == "search" and not search_term:
        note = "Enter a search term to preview and export matching policies."
    elif jobs_enabled:
        note = job_note
        path = {
            "customers": "customer-directory",
            "full": "full-policy-database",
            "search": "search-results",
        }[kind]
        extra = (("search_term", search_term),) if kind == "search" else ()
        actions = _job_actions(path, idempotency_key=idempotency_key, extra=extra)
    else:
        note = jobs_off_note
    columns = preview.columns if preview else ()
    kinds = tuple(
        ReportKindView(
            key=key,
            label=label,
            description=description,
            mode=mode,
            selected=key == kind,
            href=report_builder_href(key),
        )
        for key, (label, description, mode) in _REPORT_KIND_COPY.items()
    )
    return ReportBuilderView(
        kind=kind,
        title=title,
        kinds=kinds,
        days=days,
        window_options=window_options,
        interest_name=interest_name,
        interest_type=interest_type,
        interest_type_options=tuple(interest_type_options()),
        search_term=search_term,
        row_count=row_count,
        column_count=len(columns),
        note=note,
        actions=actions,
        columns=columns,
        rows=preview.rows if preview else (),
        empty_message=(
            "Enter a search term to see matching policies."
            if kind == "search" and not search_term
            else "No rows match these filters."
        ),
    )


def present_recent_exports(
    jobs: tuple[RecentReportJob, ...],
    *,
    now: datetime | None = None,
) -> tuple[RecentExportView, ...]:
    now = now or datetime.utcnow()
    views = []
    for job in jobs:
        snapshot = job.detail.snapshot
        artifact = job.detail.artifact
        status = snapshot.status.value
        active = status in {"queued", "running", "cancelling"}
        progress_label = None
        if status == "running" and snapshot.progress_total:
            percent = round(snapshot.progress_current / snapshot.progress_total * 100)
            progress_label = f"{min(percent, 100)}%"
        ready = (
            status == "succeeded"
            and artifact is not None
            and artifact.status.value == "ready"
            and not artifact.is_expired(now)
        )
        expired = status == "succeeded" and not ready
        can_retry = status in {"failed", "cancelled"} and not (
            artifact is not None and artifact.status.value == "ready"
        )
        views.append(
            RecentExportView(
                label=_REPORT_JOB_KINDS.get(snapshot.job_type, "Report"),
                report_format=job.report_format.upper() or "—",
                status_label="Expired" if expired else status.replace("_", " ").title(),
                tone="neutral" if expired else _JOB_STATUS_TONES.get(status, "neutral"),
                when=business_time.format_datetime(snapshot.created_at, "%b %d, %I:%M %p"),
                active=active,
                progress_label=progress_label,
                download_href=(
                    f"/database/report-jobs/{snapshot.job_id}/artifact" if ready else None
                ),
                retry_href=(
                    f"/database/report-jobs/{snapshot.job_id}/retry" if can_retry else None
                ),
                cancel_href=(
                    f"/database/report-jobs/{snapshot.job_id}/cancel"
                    if status in {"queued", "running"}
                    else None
                ),
            )
        )
    return tuple(views)


# --- Customers ledger -------------------------------------------------------

_CUSTOMER_SEGMENTS = (
    ("active", "With policies"),
    ("all", "All"),
    ("orphans", "No policies"),
)
# (column key, label, sort field or None, alignment)
_CUSTOMER_COLUMNS = (
    ("customer", "Customer", "name", "left"),
    ("contact", "Contact", None, "left"),
    ("policies", "Policies", "policies", "left"),
    ("next", "Next expiration", "next_expiration", "left"),
    ("known", "Known as", None, "left"),
)
_CUSTOMER_PREVIEW_POLICY_LIMIT = 8


@dataclass(frozen=True)
class CustomerLedgerRowView:
    id: int
    detail_href: str
    preview_href: str
    full_name: str
    secondary: str
    email: str
    phone: str
    active_policy_count: int
    policy_count: int
    next_expiration_label: str
    next_expiration_relative: str
    tone: str
    alternate_names: str
    is_orphan: bool
    needs_real_name: bool


@dataclass(frozen=True)
class CustomerLedgerView:
    rows: tuple[CustomerLedgerRowView, ...]
    segments: tuple[LedgerSegmentView, ...]
    columns: tuple[LedgerColumnView, ...]
    query: str
    filter: str
    sort: str
    page: int
    total_pages: int
    total_items: int
    start_item: int
    end_item: int
    previous_href: str | None
    next_href: str | None
    empty_title: str | None
    empty_message: str | None
    has_filters: bool
    list_state: str


@dataclass(frozen=True)
class CustomerPreviewPolicyView:
    detail_href: str
    policy_number: str
    policy_type: str
    carrier: str
    expires_label: str
    status_key: str
    status_label: str


@dataclass(frozen=True)
class CustomerPreviewView:
    customer_id: int
    detail_href: str
    email: str
    phone: str
    account: str
    party: str
    created: str
    known_as: tuple[str, ...]
    policies: tuple[CustomerPreviewPolicyView, ...]
    policy_total: int
    active_policy_count: int
    needs_real_name: bool


def _customer_list_state(*, query: str, filter_value: str, sort: str, page: int = 1) -> str:
    params = {
        "query": query,
        "filter": filter_value if filter_value != "active" else "",
        "sort": sort if sort != "name_asc" else "",
        "page": page if page != 1 else "",
    }
    return urlencode({key: value for key, value in params.items() if value != ""})


def _customer_ledger_href(**state) -> str:
    encoded = _customer_list_state(**state)
    return "/database/customers" + (f"?{encoded}" if encoded else "")


def present_customer_ledger(
    result: PageResult[CustomerSummary],
    query: CustomerSearchQuery,
    counts: CustomerSegmentCounts,
    *,
    today: date | None = None,
) -> CustomerLedgerView:
    today = today or business_time.today()
    list_state = _customer_list_state(
        query=query.query, filter_value=query.filter, sort=query.sort, page=query.page
    )
    suffix = f"?{list_state}" if list_state else ""
    rows = []
    for item in result.items:
        if item.next_expiration is not None:
            days = (item.next_expiration - today).days
            relative = f"in {days} d"
            tone = (
                "urgent"
                if days <= _LEDGER_URGENT_DAYS
                else "soon"
                if days <= EXPIRING_SEGMENT_DAYS
                else "none"
            )
            expires_label = item.next_expiration.strftime("%m/%d/%Y")
        else:
            relative, tone, expires_label = "", "none", "—"
        rows.append(
            CustomerLedgerRowView(
                id=item.id,
                detail_href=f"/database/customers/{item.id}{suffix}",
                preview_href=f"/database/customers/{item.id}/preview{suffix}",
                full_name=item.full_name,
                secondary=item.account_name or item.party_name or "No account linked",
                email=item.primary_email or "",
                phone=item.primary_phone or "",
                active_policy_count=item.active_policy_count,
                policy_count=item.policy_count,
                next_expiration_label=expires_label,
                next_expiration_relative=relative,
                tone=tone,
                alternate_names=", ".join(item.alternate_names),
                is_orphan=item.is_orphan,
                needs_real_name=item.needs_real_name_entry,
            )
        )

    def href(**overrides) -> str:
        values = {"query": query.query, "filter_value": query.filter, "sort": query.sort}
        values.update(overrides)
        return _customer_ledger_href(**values)

    segment_counts = {"active": counts.active, "all": counts.all, "orphans": counts.orphans}
    segments = tuple(
        LedgerSegmentView(
            key=key,
            label=label,
            count=segment_counts[key],
            selected=query.filter == key,
            href=href(filter_value=key),
        )
        for key, label in _CUSTOMER_SEGMENTS
    )
    sort_field, _, direction = query.sort.rpartition("_")
    columns = []
    for key, label, field, align in _CUSTOMER_COLUMNS:
        if field is None:
            columns.append(LedgerColumnView(key, label, align, None, None, ""))
            continue
        active = field == sort_field
        next_direction = "desc" if active and direction == "asc" else "asc"
        columns.append(
            LedgerColumnView(
                key=key,
                label=label,
                align=align,
                sort_href=href(sort=f"{field}_{next_direction}"),
                aria_sort=(
                    ("descending" if direction == "desc" else "ascending") if active else "none"
                ),
                arrow=("↓" if direction == "desc" else "↑") if active else "↕",
            )
        )
    start_item = (result.page - 1) * result.page_size + 1 if rows else 0
    end_item = start_item + len(rows) - 1 if rows else 0
    if result.total_items == 0 and query.query:
        empty_title = "No customers match this search"
        empty_message = "Try a customer, business, account, party, or alternate name."
    elif result.total_items == 0 and query.filter == "orphans":
        empty_title = "No orphan customer profiles"
        empty_message = "Every customer profile is currently linked to at least one policy."
    elif result.total_items == 0 and query.filter == "active":
        empty_title = "No active customer profiles"
        empty_message = "Use All to inspect profiles without linked policies."
    elif result.total_items == 0:
        empty_title = "No customer profiles yet"
        empty_message = "Customer profiles will appear after policies and identities are linked."
    else:
        empty_title = empty_message = None
    return CustomerLedgerView(
        rows=tuple(rows),
        segments=segments,
        columns=tuple(columns),
        query=query.query,
        filter=query.filter,
        sort=query.sort,
        page=result.page,
        total_pages=result.total_pages,
        total_items=result.total_items,
        start_item=start_item,
        end_item=end_item,
        previous_href=href(page=result.page - 1) if result.has_previous else None,
        next_href=href(page=result.page + 1) if result.has_next else None,
        empty_title=empty_title,
        empty_message=empty_message,
        has_filters=bool(query.query or query.filter != "active"),
        list_state=list_state,
    )


def present_customer_preview(
    customer: CustomerDetail,
    *,
    list_state: str = "",
) -> CustomerPreviewView:
    suffix = f"?{list_state}" if list_state else ""
    status_rank = {"active": 0, "future": 1}
    ordered = sorted(
        customer.policies,
        key=lambda policy: (
            status_rank.get(policy.status, 2),
            policy.expiration_date or date.max,
        ),
    )
    known_as = tuple(
        dict.fromkeys(
            [entity.name for entity in customer.entities]
            + [alias.text for alias in customer.aliases]
        )
    )
    return CustomerPreviewView(
        customer_id=customer.id,
        detail_href=f"/database/customers/{customer.id}{suffix}",
        email=customer.primary_email or "—",
        phone=customer.primary_phone or "—",
        account=customer.account_name or "No account linked",
        party=customer.party_name or "No party linked",
        created=_datetime_label(customer.created_at) if customer.created_at else "—",
        known_as=known_as,
        policies=tuple(
            CustomerPreviewPolicyView(
                detail_href=f"/database/policies/{policy.id}",
                policy_number=policy.policy_number or "No policy number",
                policy_type=format_policy_type_label(policy.policy_type),
                carrier=policy.carrier_name or "Not recorded",
                expires_label=(
                    policy.expiration_date.strftime("%m/%d/%Y") if policy.expiration_date else "—"
                ),
                status_key=policy.status,
                status_label=_status_label(policy.status),
            )
            for policy in ordered[:_CUSTOMER_PREVIEW_POLICY_LIMIT]
        ),
        policy_total=len(customer.policies),
        active_policy_count=sum(policy.status == "active" for policy in customer.policies),
        needs_real_name=customer.needs_real_name_entry,
    )
