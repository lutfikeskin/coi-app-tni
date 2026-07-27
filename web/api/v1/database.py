"""Capability-protected reads for the React Database workspace."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from core.application.authorization import Capability
from core.application.context import RequestContext
from core.application.dto.customers import CustomerSearchQuery
from core.application.dto.policies import PolicySearchQuery
from core.application.dto.reports import ExpiringPoliciesReportRequest
from core.application.errors import ApplicationValidationError, FieldError, ResourceNotFoundError
from web.api.v1.schemas.database import (
    CustomerDetailData, CustomerDetailResponse, CustomerListData, CustomerListItem,
    CustomerListResponse, DatabaseReportsData, DatabaseReportsResponse, PolicyDetailData,
    PolicyDetailResponse, PolicyListData, PolicyListItem, PolicyListResponse, ReportEstimateItem,
)
from web.security.authorization import require_http_capability

router = APIRouter(prefix="/database", tags=["api-v1-database"])


@router.get("/policies", response_model=PolicyListResponse)
def list_policies(
    request: Request,
    query: str = Query(default="", max_length=200),
    status: str = Query(default="", max_length=32),
    sort: str = Query(default="updated_desc", max_length=40),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    _context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
) -> PolicyListResponse:
    try:
        search = PolicySearchQuery(query=query, status=status, sort=sort, page=page, page_size=page_size)
    except ValueError as exc:
        raise ApplicationValidationError(
            "The policy search options are invalid.",
            field_errors=(FieldError("filters", str(exc)),),
        ) from exc
    with request.app.state.runtime.unit_of_work() as uow:
        result = request.app.state.runtime.portfolio(uow.session).list_policy_summaries(search)
    return PolicyListResponse(data=PolicyListData(
        query=search.query, status=search.status, sort=search.sort,
        page=result.page, page_size=result.page_size, total_items=result.total_items,
        total_pages=result.total_pages, has_previous=result.has_previous, has_next=result.has_next,
        items=[PolicyListItem.model_validate(item, from_attributes=True) for item in result.items],
    ))


@router.get("/policies/{policy_id}", response_model=PolicyDetailResponse)
def get_policy(
    policy_id: int,
    request: Request,
    _context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
) -> PolicyDetailResponse:
    with request.app.state.runtime.unit_of_work() as uow:
        detail = request.app.state.runtime.portfolio(uow.session).get_policy_detail_dto(policy_id)
    if detail is None:
        raise ResourceNotFoundError("The requested policy no longer exists.", error_code="policy.not_found")
    return PolicyDetailResponse(data=PolicyDetailData.model_validate(detail, from_attributes=True))


@router.get("/customers", response_model=CustomerListResponse)
def list_customers(
    request: Request,
    query: str = Query(default="", max_length=200),
    filter: str = Query(default="active", max_length=20),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    _context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
) -> CustomerListResponse:
    try:
        search = CustomerSearchQuery(query=query, filter=filter, page=page, page_size=page_size)
    except ValueError as exc:
        raise ApplicationValidationError(
            "The customer search options are invalid.",
            field_errors=(FieldError("filters", str(exc)),),
        ) from exc
    with request.app.state.runtime.unit_of_work() as uow:
        result = request.app.state.runtime.portfolio(uow.session).list_customer_summaries(search)
    return CustomerListResponse(data=CustomerListData(
        query=search.query, filter=search.filter,
        page=result.page, page_size=result.page_size, total_items=result.total_items,
        total_pages=result.total_pages, has_previous=result.has_previous, has_next=result.has_next,
        items=[CustomerListItem.model_validate(item, from_attributes=True) for item in result.items],
    ))


@router.get("/customers/{customer_id}", response_model=CustomerDetailResponse)
def get_customer(
    customer_id: int,
    request: Request,
    _context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
) -> CustomerDetailResponse:
    with request.app.state.runtime.unit_of_work() as uow:
        detail = request.app.state.runtime.portfolio(uow.session).get_customer_detail_dto(customer_id)
    if detail is None:
        raise ResourceNotFoundError("The requested customer no longer exists.", error_code="customer.not_found")
    return CustomerDetailResponse(data=CustomerDetailData.model_validate(detail, from_attributes=True))


@router.get("/reports", response_model=DatabaseReportsResponse)
def get_reports(
    request: Request,
    days: int = Query(default=30),
    query: str = Query(default="", max_length=200),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
) -> DatabaseReportsResponse:
    try:
        report_request = ExpiringPoliciesReportRequest(days=days)
    except ValueError as exc:
        raise ApplicationValidationError(
            "The report options are invalid.",
            field_errors=(FieldError("days", str(exc)),),
        ) from exc
    row_limit = request.app.state.web_settings.report_sync_row_limit
    jobs_enabled = request.app.state.web_settings.report_jobs_enabled
    cleaned_query = query.strip()
    with request.app.state.runtime.unit_of_work() as uow:
        service = request.app.state.runtime.database_reports(uow.session)
        expiring = service.estimate_expiring_policies_report(days=report_request.days, row_limit=row_limit)
        customers = service.estimate_customer_directory_report(row_limit=row_limit)
        policies = service.estimate_full_policy_database_report(row_limit=row_limit)
        search = service.estimate_search_results_report(search_term=cleaned_query, row_limit=row_limit) if cleaned_query else None
    can_export = Capability.DATABASE_EXPORT in context.capabilities

    def estimate_item(key: str, label: str, estimate, downloads: dict[str, str]) -> ReportEstimateItem:
        return ReportEstimateItem(
            key=key, label=label, row_count=estimate.row_count, row_limit=estimate.row_limit,
            within_limit=estimate.within_limit,
            synchronous_downloads=downloads if can_export and estimate.within_limit else {},
            job_creation_href="/database/reports" if can_export and jobs_enabled and not estimate.within_limit else None,
        )

    reports = [
        estimate_item("expiring", f"Expiring policies · {days} days", expiring, {
            "csv": "/database/reports/expiring-policies/csv",
            "xlsx": "/database/reports/expiring-policies/xlsx",
        }),
        estimate_item("customers", "Customer directory", customers, {}),
        estimate_item("policies", "Full policy database", policies, {}),
    ]
    if search is not None:
        reports.append(estimate_item("search", f"Search results · {cleaned_query}", search, {}))
    return DatabaseReportsResponse(data=DatabaseReportsData(
        days=days, query=cleaned_query, jobs_enabled=jobs_enabled, can_export=can_export, reports=reports,
    ))
