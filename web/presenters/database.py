"""Display-only view models for the policy database workspace."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from urllib.parse import urlencode

from core.application.dto.common import PageResult
from core.application.dto.policies import PolicyDetail, PolicySearchQuery, PolicySummary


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


@dataclass(frozen=True)
class PolicyDetailView:
    policy: PolicyDetail
    status_label: str
    term: str
    updated_back_href: str
    notice: str | None = None
    notice_tone: str = "success"


@dataclass(frozen=True)
class PolicyEditorView:
    policy_id: int
    policy_number: str
    version: int
    values: dict[str, str]
    errors: dict[str, str]
    message: str | None
    cancel_href: str


def _date_label(value: date | None) -> str:
    return value.strftime("%b %d, %Y") if value else "Not available"


def _datetime_label(value: datetime) -> str:
    return value.strftime("%b %d, %Y")


def _status_label(value: str) -> str:
    return value.replace("_", " ").title()


def _query_href(query: PolicySearchQuery, *, page: int) -> str:
    params = {
        "query": query.query,
        "status": query.status,
        "sort": query.sort,
        "page": page,
    }
    return "/database/policies?" + urlencode({key: value for key, value in params.items() if value not in {"", 1}})


def present_policy_results(
    result: PageResult[PolicySummary],
    query: PolicySearchQuery,
) -> PolicyResultsView:
    rows = tuple(
        PolicyRowView(
            id=item.id,
            detail_href=f"/database/policies/{item.id}",
            policy_number=item.policy_number or "No policy number",
            insured_name=item.insured_name,
            carrier=item.carrier_name or item.underwriter_name or "Carrier not recorded",
            policy_type=(item.policy_type or "Unclassified").replace("_", " ").title(),
            term=f"{_date_label(item.effective_date)} – {_date_label(item.expiration_date)}",
            status_key=item.status,
            status_label=_status_label(item.status),
            updated_label=_datetime_label(item.updated_at),
        )
        for item in result.items
    )
    start_item = (result.page - 1) * result.page_size + 1 if rows else 0
    end_item = start_item + len(rows) - 1 if rows else 0
    if result.total_items == 0 and query.query:
        empty_title = "No policies match this search"
        empty_message = "Try a policy number, insured, carrier, or customer name."
    elif result.total_items == 0:
        empty_title = "No policy records yet"
        empty_message = "Policies will appear here after they are added through the production workflow."
    else:
        empty_title = empty_message = None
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
        previous_href=_query_href(query, page=result.page - 1) if result.has_previous else None,
        next_href=_query_href(query, page=result.page + 1) if result.has_next else None,
        empty_title=empty_title,
        empty_message=empty_message,
    )


def present_policy_detail(
    policy: PolicyDetail,
    *,
    back_href: str = "/database/policies",
    notice: str | None = None,
    notice_tone: str = "success",
) -> PolicyDetailView:
    return PolicyDetailView(
        policy=policy,
        status_label=_status_label(policy.status),
        term=f"{_date_label(policy.effective_date)} – {_date_label(policy.expiration_date)}",
        updated_back_href=back_href,
        notice=notice,
        notice_tone=notice_tone,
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
