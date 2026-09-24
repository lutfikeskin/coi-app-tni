"""Display-only view models for the policy database workspace."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime
from urllib.parse import urlencode

from core.application.dto.common import PageResult
from core.application.dto.customers import CustomerDetail, CustomerSearchQuery, CustomerSummary
from core.application.dto.policies import (
    AssignmentCandidate,
    AssignmentGroup,
    CustomerAssignmentContext,
    PolicyDetail,
    PolicyHistoryEntry,
    PolicySearchQuery,
    PolicySummary,
)
from core.application.dto.reports import (
    AdditionalInterestsReportEstimate,
    CustomerDirectoryReportEstimate,
    FullPolicyDatabaseReportEstimate,
    ReportEstimate,
    SearchResultsReportEstimate,
)
from core.application.policy_collection_edits import (
    coverage_code_options,
    eligible_vehicle_options,
    interest_type_options,
)
from core.application.policy_normalization import format_policy_type_label
from core.display_format import coverage_display_order
from core.insured_entity import is_organization_name
from integrations.bitrix.client import deal_url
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

POLICY_COLUMN_KEYS = (
    "policy",
    "insured",
    "carrier",
    "type",
    "term",
    "status",
    "updated",
    "interest_name",
    "interest_type",
    "customer_email",
    "sales_manager",
    "responsible_agent",
    "bitrix_deal",
)
DEFAULT_POLICY_COLUMNS = (
    "policy",
    "insured",
    "carrier",
    "type",
    "term",
    "status",
)
_POLICY_COLUMN_LABELS = {
    "policy": "Policy",
    "insured": "Insured",
    "carrier": "Carrier",
    "type": "Type",
    "term": "Term",
    "status": "Status",
    "updated": "Updated",
    "interest_name": "Additional Interest",
    "interest_type": "Interest Type",
    "customer_email": "Customer Email",
    "sales_manager": "Sales Manager",
    "responsible_agent": "Responsible Agent",
    "bitrix_deal": "Bitrix Deal",
}
_POLICY_COLUMN_SORTS = {
    "policy": "policy_number_asc",
    "insured": "insured_name_asc",
    "term": "expiration_asc",
    "updated": "updated_desc",
}
_POLICY_COLUMN_KEY_SET = frozenset(POLICY_COLUMN_KEYS)


@dataclass(frozen=True)
class PolicyRowView:
    id: int
    detail_href: str
    policy_number: str
    insured_name: str
    carrier: str
    policy_type: str
    term: str
    status_key: str
    status_label: str
    updated_label: str
    matched_interest_names: str = ""
    matched_interest_types: str = ""
    customer_email: str = ""
    sales_manager: str = ""
    responsible_agent: str = ""
    bitrix_deal_href: str = ""


@dataclass(frozen=True)
class PolicyColumnOptionView:
    key: str
    label: str
    selected: bool
    sortable: bool
    sort_key: str | None
    sort_href: str | None
    aria_sort: str | None


@dataclass(frozen=True)
class PolicyResultsView:
    rows: tuple[PolicyRowView, ...]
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
    show_interest_columns: bool = False
    visible_columns: tuple[str, ...] = DEFAULT_POLICY_COLUMNS
    column_options: tuple[PolicyColumnOptionView, ...] = ()
    cols_param: str = ""
    table_controls_enabled: bool = False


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


@dataclass(frozen=True)
class CustomerRowView:
    id: int
    detail_href: str
    full_name: str
    account_name: str
    contact: str
    policy_summary: str
    alternate_names: str
    is_orphan: bool


@dataclass(frozen=True)
class CustomerResultsView:
    rows: tuple[CustomerRowView, ...]
    query: str
    filter: str
    page: int
    total_pages: int
    total_items: int
    start_item: int
    end_item: int
    previous_href: str | None
    next_href: str | None
    empty_title: str | None
    empty_message: str | None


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


@dataclass(frozen=True)
class DatabaseReportEstimateView:
    days: int
    row_count: int
    row_limit: int
    within_limit: bool
    status_label: str
    message: str
    csv_href: str | None
    xlsx_href: str | None


@dataclass(frozen=True)
class AdditionalInterestsReportEstimateView:
    name: str
    interest_type: str
    row_count: int
    row_limit: int
    within_limit: bool
    status_label: str
    message: str
    csv_href: str | None
    xlsx_href: str | None
    interest_type_options: tuple[str, ...]


@dataclass(frozen=True)
class CustomerDirectoryReportEstimateView:
    row_count: int
    row_limit: int
    within_limit: bool
    status_label: str
    message: str
    jobs_available: bool


@dataclass(frozen=True)
class FullPolicyDatabaseReportEstimateView:
    row_count: int
    row_limit: int
    within_limit: bool
    status_label: str
    message: str
    jobs_available: bool


@dataclass(frozen=True)
class SearchResultsReportEstimateView:
    search_term: str
    row_count: int
    row_limit: int
    within_limit: bool
    status_label: str
    message: str
    jobs_available: bool
    can_generate: bool


@dataclass(frozen=True)
class PolicyEditorView:
    policy_id: int
    policy_number: str
    version: int
    values: dict[str, str]
    errors: dict[str, str]
    message: str | None
    cancel_href: str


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
    return value.strftime("%b %d, %Y")


def _status_label(value: str) -> str:
    return value.replace("_", " ").title()


def parse_policy_columns(raw_cols: list[str] | str | None) -> tuple[str, ...] | None:
    """Return an allowlisted column tuple, or None when the caller did not set cols."""
    if raw_cols is None:
        return None
    if isinstance(raw_cols, str):
        tokens = raw_cols.split(",")
    else:
        tokens = []
        for item in raw_cols:
            tokens.extend(str(item).split(","))
    if not tokens:
        return None
    seen: list[str] = []
    for part in tokens:
        key = part.strip().lower()
        if key in _POLICY_COLUMN_KEY_SET and key not in seen:
            seen.append(key)
    if not seen:
        return None
    return tuple(seen)


def _query_href(
    query: PolicySearchQuery,
    *,
    page: int,
    base_path: str = "/database/policies",
    cols_param: str = "",
    sort: str | None = None,
) -> str:
    params = {
        "query": query.query,
        "status": query.status,
        "sort": sort if sort is not None else query.sort,
        "page": page,
        "cols": cols_param,
    }
    return (
        base_path
        + "?"
        + urlencode({key: value for key, value in params.items() if value not in {"", 1}})
    )


def present_policy_results(
    result: PageResult[PolicySummary],
    query: PolicySearchQuery,
    *,
    base_path: str = "/database/policies",
    detail_base_path: str | None = None,
    empty_title: str | None = None,
    empty_message: str | None = None,
    cols: list[str] | str | None = None,
    table_controls_enabled: bool = False,
    bitrix_portal_url: str = "",
) -> PolicyResultsView:
    detail_root = detail_base_path or "/database/policies"
    rows = tuple(
        PolicyRowView(
            id=item.id,
            detail_href=f"{detail_root}/{item.id}",
            policy_number=item.policy_number or "No policy number",
            insured_name=item.insured_name,
            carrier=item.carrier_name or item.underwriter_name or "Carrier not recorded",
            policy_type=format_policy_type_label(item.policy_type),
            term=f"{_date_label(item.effective_date)} – {_date_label(item.expiration_date)}",
            status_key=item.status,
            status_label=_status_label(item.status),
            updated_label=_datetime_label(item.updated_at),
            matched_interest_names=item.matched_interest_names,
            matched_interest_types=item.matched_interest_types,
            customer_email=item.customer_email,
            sales_manager=item.sales_manager,
            responsible_agent=item.responsible_agent,
            bitrix_deal_href=deal_url(bitrix_portal_url, item.bitrix_deal_id),
        )
        for item in result.items
    )
    start_item = (result.page - 1) * result.page_size + 1 if rows else 0
    end_item = start_item + len(rows) - 1 if rows else 0
    if result.total_items == 0 and query.query:
        empty_title = "No policies match this search"
        empty_message = "Try a policy number, insured name, VIN, or Additional Interest."
    elif result.total_items == 0:
        empty_title = empty_title or "No policy records yet"
        empty_message = (
            empty_message
            or "Policies will appear here after they are added through the production workflow."
        )
    else:
        empty_title = empty_message = None

    explicit_columns = parse_policy_columns(cols)
    auto_interest = bool(query.query) and any(
        row.matched_interest_names or row.matched_interest_types for row in rows
    )
    if explicit_columns is None:
        visible_columns = list(DEFAULT_POLICY_COLUMNS)
        if auto_interest:
            visible_columns.extend(("interest_name", "interest_type"))
        cols_param = ""
    else:
        visible_columns = list(explicit_columns)
        cols_param = ",".join(visible_columns)

    show_interest_columns = "interest_name" in visible_columns or "interest_type" in visible_columns
    column_options = tuple(
        PolicyColumnOptionView(
            key=key,
            label=_POLICY_COLUMN_LABELS[key],
            selected=key in visible_columns,
            sortable=key in _POLICY_COLUMN_SORTS and table_controls_enabled,
            sort_key=_POLICY_COLUMN_SORTS.get(key),
            sort_href=(
                _query_href(
                    query,
                    page=1,
                    base_path=base_path,
                    cols_param=cols_param,
                    sort=_POLICY_COLUMN_SORTS[key],
                )
                if key in _POLICY_COLUMN_SORTS and table_controls_enabled
                else None
            ),
            aria_sort=(
                ("descending" if query.sort.endswith("_desc") else "ascending")
                if _POLICY_COLUMN_SORTS.get(key) == query.sort
                else "none"
                if key in _POLICY_COLUMN_SORTS and table_controls_enabled
                else None
            ),
        )
        for key in POLICY_COLUMN_KEYS
    )
    return PolicyResultsView(
        rows=rows,
        query=query.query,
        status=query.status,
        sort=query.sort,
        page=result.page,
        total_pages=result.total_pages,
        total_items=result.total_items,
        start_item=start_item,
        end_item=end_item,
        previous_href=(
            _query_href(query, page=result.page - 1, base_path=base_path, cols_param=cols_param)
            if result.has_previous
            else None
        ),
        next_href=(
            _query_href(query, page=result.page + 1, base_path=base_path, cols_param=cols_param)
            if result.has_next
            else None
        ),
        empty_title=empty_title,
        empty_message=empty_message,
        show_interest_columns=show_interest_columns,
        visible_columns=tuple(visible_columns),
        column_options=column_options,
        cols_param=cols_param,
        table_controls_enabled=table_controls_enabled,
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


@dataclass(frozen=True)
class AssignmentGroupView:
    group_key: str
    display_name: str
    account_id: int | None
    policy_count: int
    policies: tuple[AssignmentGroupPolicyView, ...]
    detail_href: str


def present_assignment_groups(
    groups: tuple[AssignmentGroup, ...],
) -> tuple[AssignmentGroupView, ...]:
    return tuple(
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
                )
                for p in group.policies
            ),
            detail_href=f"/database/needs-customer-assignment/group/{group.group_key}",
        )
        for group in groups
    )


def _customer_query_href(query: CustomerSearchQuery, *, page: int) -> str:
    params = {
        "query": query.query,
        "filter": query.filter,
        "page": page,
    }
    filtered = {
        key: value
        for key, value in params.items()
        if value not in {"", 1} and not (key == "filter" and value == "active")
    }
    return "/database/customers" + (f"?{urlencode(filtered)}" if filtered else "")


def present_customer_results(
    result: PageResult[CustomerSummary],
    query: CustomerSearchQuery,
) -> CustomerResultsView:
    state_params = {
        "query": query.query,
        "filter": query.filter,
        "page": query.page,
    }
    encoded_state = urlencode(
        {
            key: value
            for key, value in state_params.items()
            if value not in {"", 1} and not (key == "filter" and value == "active")
        }
    )
    rows = tuple(
        CustomerRowView(
            id=item.id,
            detail_href=(
                f"/database/customers/{item.id}?{encoded_state}"
                if encoded_state
                else f"/database/customers/{item.id}"
            ),
            full_name=item.full_name,
            account_name=item.account_name or item.party_name or "No account linked",
            contact=" · ".join(value for value in (item.primary_email, item.primary_phone) if value)
            or "No contact details",
            policy_summary=(
                f"{item.active_policy_count} active · {item.policy_count} total"
                if item.policy_count
                else "No policies"
            ),
            alternate_names=", ".join(item.alternate_names) or "No alternate names",
            is_orphan=item.is_orphan,
        )
        for item in result.items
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
        empty_message = "Use All customers to inspect profiles without linked policies."
    elif result.total_items == 0:
        empty_title = "No customer profiles yet"
        empty_message = "Customer profiles will appear after policies and identities are linked."
    else:
        empty_title = empty_message = None
    return CustomerResultsView(
        rows=rows,
        query=query.query,
        filter=query.filter,
        page=result.page,
        total_pages=result.total_pages,
        total_items=result.total_items,
        start_item=start_item,
        end_item=end_item,
        previous_href=_customer_query_href(query, page=result.page - 1)
        if result.has_previous
        else None,
        next_href=_customer_query_href(query, page=result.page + 1) if result.has_next else None,
        empty_title=empty_title,
        empty_message=empty_message,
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
) -> CustomerDetailView:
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
    policies = tuple(
        CustomerPolicyView(
            detail_href=f"/database/policies/{policy.id}",
            policy_number=policy.policy_number,
            policy_type=format_policy_type_label(policy.policy_type),
            carrier=policy.carrier_name or "Carrier not recorded",
            term=f"{_date_label(policy.effective_date)} – {_date_label(policy.expiration_date)}",
            status_key=policy.status,
            status_label=_status_label(policy.status),
        )
        for policy in customer.policies
    )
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
        email=customer.primary_email or "Not recorded",
        phone=customer.primary_phone or "Not recorded",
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
    )


def present_database_report_estimate(
    estimate: ReportEstimate,
) -> DatabaseReportEstimateView:
    if estimate.within_limit:
        status_label = "Available for synchronous download"
        if estimate.row_count:
            message = (
                f"{estimate.row_count} policies expire within {estimate.days} days. "
                "Choose CSV or Excel to generate the report now."
            )
        else:
            message = (
                f"No policies expire within {estimate.days} days. Empty downloads remain available."
            )
        csv_href = f"/database/reports/expiring-policies/csv?days={estimate.days}"
        xlsx_href = f"/database/reports/expiring-policies/xlsx?days={estimate.days}"
    else:
        status_label = "Tracked generation required"
        message = (
            f"This report contains {estimate.row_count} policies, above the synchronous limit "
            f"of {estimate.row_limit}. Large-report jobs and private expiring artifacts are not enabled yet."
        )
        csv_href = xlsx_href = None
    return DatabaseReportEstimateView(
        days=estimate.days,
        row_count=estimate.row_count,
        row_limit=estimate.row_limit,
        within_limit=estimate.within_limit,
        status_label=status_label,
        message=message,
        csv_href=csv_href,
        xlsx_href=xlsx_href,
    )


def present_additional_interests_report_estimate(
    estimate: AdditionalInterestsReportEstimate,
) -> AdditionalInterestsReportEstimateView:
    type_options = tuple(interest_type_options())
    if estimate.within_limit:
        status_label = "Available for synchronous download"
        if estimate.row_count:
            message = (
                f"{estimate.row_count} additional interest relationships match these filters. "
                "Choose CSV or Excel to generate the report now."
            )
        else:
            message = (
                "No additional interests match these filters. Empty downloads remain available."
            )
        csv_href = "/database/reports/additional-interests/csv"
        xlsx_href = "/database/reports/additional-interests/xlsx"
    else:
        status_label = "Tracked generation required"
        message = (
            f"This report contains {estimate.row_count} relationships, above the synchronous limit "
            f"of {estimate.row_limit}. Reduce the filters or wait for durable report-job adapters."
        )
        csv_href = xlsx_href = None
    return AdditionalInterestsReportEstimateView(
        name=estimate.name,
        interest_type=estimate.interest_type,
        row_count=estimate.row_count,
        row_limit=estimate.row_limit,
        within_limit=estimate.within_limit,
        status_label=status_label,
        message=message,
        csv_href=csv_href,
        xlsx_href=xlsx_href,
        interest_type_options=type_options,
    )


def present_customer_directory_report_estimate(
    estimate: CustomerDirectoryReportEstimate,
    *,
    report_jobs_enabled: bool,
) -> CustomerDirectoryReportEstimateView:
    if report_jobs_enabled:
        status_label = "Available as tracked job"
        if estimate.row_count:
            message = (
                f"{estimate.row_count} customers match the directory export. "
                "Generate CSV or Excel in the background; downloads use a private expiring artifact."
            )
        else:
            message = (
                "No customers are currently in the directory. "
                "Empty background exports remain available for verification."
            )
    else:
        status_label = "Tracked generation required"
        message = (
            f"This directory contains {estimate.row_count} customers "
            f"(synchronous warning limit {estimate.row_limit}). "
            "Enable report jobs to generate a private expiring artifact."
        )
    return CustomerDirectoryReportEstimateView(
        row_count=estimate.row_count,
        row_limit=estimate.row_limit,
        within_limit=estimate.within_limit,
        status_label=status_label,
        message=message,
        jobs_available=report_jobs_enabled,
    )


def present_full_policy_database_report_estimate(
    estimate: FullPolicyDatabaseReportEstimate,
    *,
    report_jobs_enabled: bool,
) -> FullPolicyDatabaseReportEstimateView:
    if report_jobs_enabled:
        status_label = "Available as tracked job"
        if estimate.row_count:
            message = (
                f"{estimate.row_count} policies match the full database export. "
                "Generate CSV (zip) or Excel in the background; downloads use a private expiring artifact."
            )
        else:
            message = (
                "No policies are currently in the database. "
                "Empty background exports remain available for verification."
            )
    else:
        status_label = "Tracked generation required"
        message = (
            f"This database contains {estimate.row_count} policies "
            f"(synchronous warning limit {estimate.row_limit}). "
            "Enable report jobs to generate a private expiring artifact."
        )
    return FullPolicyDatabaseReportEstimateView(
        row_count=estimate.row_count,
        row_limit=estimate.row_limit,
        within_limit=estimate.within_limit,
        status_label=status_label,
        message=message,
        jobs_available=report_jobs_enabled,
    )


def present_search_results_report_estimate(
    estimate: SearchResultsReportEstimate | None,
    *,
    search_term: str,
    row_limit: int,
    report_jobs_enabled: bool,
) -> SearchResultsReportEstimateView:
    cleaned = (search_term or "").strip()
    if not cleaned:
        return SearchResultsReportEstimateView(
            search_term="",
            row_count=0,
            row_limit=row_limit,
            within_limit=True,
            status_label="Search term required",
            message=(
                "Enter a policy search term to estimate matching exports. "
                "The job stores the server-owned term, not the visible results page."
            ),
            jobs_available=report_jobs_enabled,
            can_generate=False,
        )
    assert estimate is not None
    if report_jobs_enabled:
        status_label = "Available as tracked job"
        if estimate.row_count:
            message = (
                f"{estimate.row_count} policies match “{estimate.search_term}”. "
                "Generate CSV (zip) or Excel in the background; downloads use a private expiring artifact."
            )
        else:
            message = (
                f"No policies currently match “{estimate.search_term}”. "
                "Empty background exports remain available for verification."
            )
    else:
        status_label = "Tracked generation required"
        message = (
            f"Search “{estimate.search_term}” matches {estimate.row_count} policies "
            f"(synchronous warning limit {estimate.row_limit}). "
            "Enable report jobs to generate a private expiring artifact."
        )
    return SearchResultsReportEstimateView(
        search_term=estimate.search_term,
        row_count=estimate.row_count,
        row_limit=estimate.row_limit,
        within_limit=estimate.within_limit,
        status_label=status_label,
        message=message,
        jobs_available=report_jobs_enabled,
        can_generate=report_jobs_enabled,
    )


def present_policy_detail(
    policy: PolicyDetail,
    *,
    back_href: str = "/database/policies",
    notice: str | None = None,
    notice_tone: str = "success",
    bitrix_portal_url: str = "",
) -> PolicyDetailView:
    if back_href.startswith("/policies/process/jobs/") and back_href.endswith("/review"):
        back_label = "← Back to review"
    else:
        back_label = "← Back to policies"
    return PolicyDetailView(
        policy=policy,
        status_label=_status_label(policy.status),
        term=f"{_date_label(policy.effective_date)} – {_date_label(policy.expiration_date)}",
        updated_back_href=back_href,
        updated_back_label=back_label,
        history_href=f"/database/policies/{policy.id}/history",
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
        cancel_href=f"/database/policies/{policy.id}",
    )


def present_policy_history(
    result: PageResult[PolicyHistoryEntry],
    *,
    policy_id: int,
    selected_entry_key: str | None = None,
) -> PolicyHistoryView:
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
                entry_key=entry_key,
                timestamp=item.timestamp.strftime("%b %d, %Y · %I:%M %p"),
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
    base = f"/database/policies/{policy_id}/history"
    return PolicyHistoryView(
        policy_id=policy_id,
        page=result.page,
        entries=entries,
        selected_entry=selected_entry,
        total_items=result.total_items,
        page_label=f"Page {result.page} of {max(1, result.total_pages)}",
        previous_href=f"{base}?page={result.page - 1}" if result.has_previous else None,
        next_href=f"{base}?page={result.page + 1}" if result.has_next else None,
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
            VehicleEditorRowView(index=index, values=row, errors=(errors or {}).get(index, {}))
            for index, row in enumerate(rows)
        ),
        message=message,
        collection_error=collection_error,
        cancel_href=f"/database/policies/{policy.id}",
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
        cancel_href=f"/database/policies/{policy.id}",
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
        rows = [
            {
                "coverage_code": coverage.code or "",
                "vehicle_vin": coverage.vehicle_vin or "",
                "per_person": str(coverage.per_person or ""),
                "per_accident": str(coverage.per_accident or ""),
                "per_occurrence": str(coverage.per_occurrence or ""),
                "combined_single_limit": str(coverage.combined_single_limit or ""),
                "aggregate": str(coverage.aggregate or ""),
                "deductible": str(coverage.deductible) if coverage.deductible is not None else "",
                "limit_descriptor": coverage.descriptor or "",
            }
            for coverage in policy.coverages
        ]
    return CoverageEditorView(
        policy_id=policy.id,
        version=policy.version,
        rows=tuple(
            CoverageEditorRowView(index=index, values=row, errors=(errors or {}).get(index, {}))
            for index, row in sorted(
                enumerate(rows), key=lambda item: coverage_display_order(item[1])
            )
        ),
        code_options=coverage_code_options(),
        vehicle_options=eligible_vehicle_options(policy.vehicles),
        message=message,
        collection_error=collection_error,
        cancel_href=f"/database/policies/{policy.id}",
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
        cancel_href=f"/database/policies/{policy.id}",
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
