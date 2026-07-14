"""Display-only view models for the policy database workspace."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime
from urllib.parse import urlencode

from core.application.dto.common import PageResult
from core.coverage_ontology import COVERAGE_REGISTRY
from utils.vehicle_utils import normalize_vin

from core.application.dto.policies import (
    PolicyDetail,
    PolicyHistoryEntry,
    PolicySearchQuery,
    PolicySummary,
)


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


@dataclass(frozen=True)
class PolicyHistoryChangeView:
    field: str
    old_value: str
    new_value: str


@dataclass(frozen=True)
class PolicyHistoryEntryView:
    timestamp: str
    source: str
    event_type: str
    version_label: str
    changes: tuple[PolicyHistoryChangeView, ...]


@dataclass(frozen=True)
class PolicyHistoryView:
    entries: tuple[PolicyHistoryEntryView, ...]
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


def _history_value(value: object) -> str:
    if value is None:
        return "Not set"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, (dict, list, tuple)):
        rendered = json.dumps(value, sort_keys=True, ensure_ascii=False)
    else:
        rendered = str(value)
    return rendered if len(rendered) <= 1000 else rendered[:997] + "…"


def present_policy_history(
    result: PageResult[PolicyHistoryEntry],
    *,
    policy_id: int,
) -> PolicyHistoryView:
    entries = tuple(
        PolicyHistoryEntryView(
            timestamp=item.timestamp.strftime("%b %d, %Y · %I:%M %p"),
            source=(item.source or "Unknown source").replace("_", " ").title(),
            event_type=item.event_type.replace("_", " ").title(),
            version_label=f"History version {item.policy_version}",
            changes=tuple(
                PolicyHistoryChangeView(
                    field=change.field.replace("_", " ").title(),
                    old_value=_history_value(change.old_value),
                    new_value=_history_value(change.new_value),
                )
                for change in item.changes
            ),
        )
        for item in result.items
    )
    base = f"/database/policies/{policy_id}/history"
    return PolicyHistoryView(
        entries=entries,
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
                "deductible": str(coverage.deductible or ""),
                "limit_descriptor": coverage.descriptor or "",
            }
            for coverage in policy.coverages
        ]
    vin_counts: dict[str, int] = {}
    vehicles_by_vin: dict[str, str] = {}
    for vehicle in policy.vehicles:
        vin = normalize_vin(vehicle.vin)
        if not vin:
            continue
        vin_counts[vin] = vin_counts.get(vin, 0) + 1
        vehicles_by_vin[vin] = " ".join(
            part for part in (str(vehicle.year or ""), vehicle.make or "", vehicle.model or "", vin) if part
        )
    vehicle_options = tuple(
        (vin, label)
        for vin, label in sorted(vehicles_by_vin.items())
        if vin_counts[vin] == 1
    )
    return CoverageEditorView(
        policy_id=policy.id,
        version=policy.version,
        rows=tuple(
            CoverageEditorRowView(index=index, values=row, errors=(errors or {}).get(index, {}))
            for index, row in enumerate(rows)
        ),
        code_options=tuple(
            (code, str(meta["display_name"]))
            for code, meta in sorted(COVERAGE_REGISTRY.items())
        ),
        vehicle_options=vehicle_options,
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
        type_options=(
            "Certificate Holder", "Additional Insured", "Loss Payee", "Lienholder", "Other"
        ),
        message=message,
        collection_error=collection_error,
        cancel_href=f"/database/policies/{policy.id}",
    )
