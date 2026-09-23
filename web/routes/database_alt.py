"""Alternative Database workspace: parallel read routes + alternate skin.

Design preview only. It reuses the same application services, presenters, and
mutation endpoints as the primary ``/database`` workspace; the classic UI and
its routes stay untouched. Detail/mutation pages intentionally remain on the
classic design while the list workspaces are reskinned under ``/database-alt``.
"""

from __future__ import annotations

from uuid import uuid4

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from core.application.authorization import Capability
from core.application.context import RequestContext
from core.application.dto.customers import CustomerSearchQuery
from core.application.dto.policies import PolicySearchQuery
from core.application.dto.reports import ExpiringPoliciesReportRequest
from core.application.errors import ApplicationValidationError, FieldError
from web.htmx import HTMX_VARY_HEADERS, hx_target_id, wants_partial_page
from web.presenters.database import (
    present_additional_interests_report_estimate,
    present_assignment_groups,
    present_customer_directory_report_estimate,
    present_customer_results,
    present_database_report_estimate,
    present_full_policy_database_report_estimate,
    present_policy_results,
    present_search_results_report_estimate,
)
from web.routes.shell import build_shell_context
from web.security.authorization import require_http_capability

router = APIRouter(tags=["policy-database-alt"])
templates = Jinja2Templates(directory="web/templates")

ALT_POLICIES = "/database-alt/policies"
ALT_CUSTOMERS = "/database-alt/customers"
ALT_ASSIGNMENT = "/database-alt/needs-customer-assignment"
ALT_REPORTS = "/database-alt/reports"

_STATUS_OPTIONS = (
    ("", "All statuses"),
    ("active", "Active"),
    ("future", "Future"),
    ("expired", "Expired"),
    ("canceled", "Canceled"),
    ("non_renewed", "Non-renewed"),
    ("replaced", "Replaced"),
)
_SORT_OPTIONS = (
    ("updated_desc", "Recently updated"),
    ("policy_number_asc", "Policy number"),
    ("insured_name_asc", "Insured name"),
    ("expiration_asc", "Expiration date"),
)
_CUSTOMER_FILTER_OPTIONS = (
    ("active", "Active customers"),
    ("all", "All customers"),
    ("orphans", "Orphans only"),
)


def _queue_count(request: Request) -> int:
    """Cheap badge count for the rail; mirrors the classic queue scope."""
    with request.app.state.runtime.unit_of_work() as uow:
        portfolio = request.app.state.runtime.portfolio(uow.session)
        return portfolio.list_needs_customer_assignment(
            PolicySearchQuery(page=1, page_size=1)
        ).total_items


def _alt_shell(request: Request, context: RequestContext, *, tab: str, page_title: str) -> dict:
    shell = build_shell_context(request, context)
    shell.update(
        {
            "page_title": page_title,
            "active_db_alt_tab": tab,
            "db_alt_queue_count": _queue_count(request),
        }
    )
    return shell


def _alt_page(
    request: Request,
    context: RequestContext,
    *,
    tab: str,
    page_title: str,
    content_template: str,
    extra: dict,
    status_code: int = 200,
) -> HTMLResponse:
    shell = _alt_shell(request, context, tab=tab, page_title=page_title)
    shell.update(extra)
    shell["db_alt_content_template"] = content_template
    return templates.TemplateResponse(
        request=request,
        name="pages/database_alt.html",
        context=shell,
        status_code=status_code,
        headers={"Vary": HTMX_VARY_HEADERS},
    )


@router.get("/database-alt")
def database_alt_root():
    return RedirectResponse(ALT_POLICIES, status_code=303)


@router.get(ALT_POLICIES, response_class=HTMLResponse)
def database_alt_policies(
    request: Request,
    query: str = "",
    status: str = "",
    sort: str = "updated_desc",
    page: int = 1,
    cols: list[str] = Query(default=[]),
    deleted: str = "",
    cleanup: str = "",
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
):
    try:
        search = PolicySearchQuery(
            query=query,
            status=status,
            sort=sort,
            page=page,
            page_size=25,
        )
    except ValueError as exc:
        raise ApplicationValidationError(
            "The policy search options are invalid.",
            field_errors=(FieldError("filters", str(exc)),),
        ) from exc

    with request.app.state.runtime.unit_of_work() as uow:
        portfolio = request.app.state.runtime.portfolio(uow.session)
        result = portfolio.list_policy_summaries(search)
        (
            total_policies,
            total_vehicles,
            _total_premium,
            active_policies,
            needs_assignment,
        ) = portfolio.query.get_dashboard_metrics()
    view = present_policy_results(
        result,
        search,
        cols=cols or None,
        base_path=ALT_POLICIES,
        detail_base_path="/database/policies",
        table_controls_enabled=True,
    )
    results_url = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    list_notice = None
    if deleted:
        cleanup_messages = {
            "removed": " The orphaned extraction-only customer profile was also removed.",
            "retained": " The linked customer profile was retained.",
            "none": "",
        }
        list_notice = f"Policy {deleted} was deleted.{cleanup_messages.get(cleanup, '')}"

    if wants_partial_page(request):
        return templates.TemplateResponse(
            request=request,
            name="fragments/db_alt_policy_results.html",
            context={"results": view, "results_url": results_url},
            headers={"Vary": HTMX_VARY_HEADERS},
        )

    return _alt_page(
        request,
        context,
        tab="policies",
        page_title="Database · Policies",
        content_template="fragments/db_alt_policies_content.html",
        extra={
            "results": view,
            "results_url": results_url,
            "list_notice": list_notice,
            "status_options": _STATUS_OPTIONS,
            "sort_options": _SORT_OPTIONS,
            "db_alt_stats": {
                "total": total_policies,
                "active": active_policies,
                "vehicles": total_vehicles,
                "needs_assignment": needs_assignment,
            },
        },
    )


@router.get(ALT_CUSTOMERS, response_class=HTMLResponse)
def database_alt_customers(
    request: Request,
    query: str = "",
    filter: str = "active",
    page: int = 1,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
):
    try:
        search = CustomerSearchQuery(
            query=query,
            filter=filter,
            page=page,
            page_size=24,
        )
    except ValueError as exc:
        raise ApplicationValidationError(
            "The customer search options are invalid.",
            field_errors=(FieldError("filters", str(exc)),),
        ) from exc
    with request.app.state.runtime.unit_of_work() as uow:
        result = request.app.state.runtime.portfolio(uow.session).list_customer_summaries(search)
    view = present_customer_results(result, search, base_path=ALT_CUSTOMERS)

    if wants_partial_page(request):
        return templates.TemplateResponse(
            request=request,
            name="fragments/db_alt_customer_results.html",
            context={"results": view},
            headers={"Vary": HTMX_VARY_HEADERS},
        )

    return _alt_page(
        request,
        context,
        tab="customers",
        page_title="Database · Customers",
        content_template="fragments/db_alt_customers_content.html",
        extra={
            "results": view,
            "customer_filter_options": _CUSTOMER_FILTER_OPTIONS,
        },
    )


@router.get(ALT_ASSIGNMENT, response_class=HTMLResponse)
def database_alt_assignment(
    request: Request,
    page: int = 1,
    assigned: str = "",
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
):
    try:
        search = PolicySearchQuery(page=page, page_size=25)
    except ValueError as exc:
        raise ApplicationValidationError(
            "The assignment queue page is invalid.",
            field_errors=(FieldError("page", str(exc)),),
        ) from exc

    with request.app.state.runtime.unit_of_work() as uow:
        portfolio = request.app.state.runtime.portfolio(uow.session, actor=context.actor)
        result = portfolio.list_needs_customer_assignment(search)
        groups_raw = portfolio.list_needs_customer_assignment_grouped()
    view = present_policy_results(
        result,
        search,
        base_path=ALT_ASSIGNMENT,
        detail_base_path="/database/needs-customer-assignment",
        empty_title="No policies need customer assignment",
        empty_message="Every active policy has a servicing person. New ones appear here when they are saved without one.",
    )
    groups = present_assignment_groups(groups_raw)
    assignment_notice = (
        "Customer assigned. That policy left the queue."
        if assigned.strip().lower() in {"1", "true", "yes"}
        else None
    )
    results_url = ALT_ASSIGNMENT + (f"?page={page}" if page > 1 else "")

    if wants_partial_page(request):
        return templates.TemplateResponse(
            request=request,
            name="fragments/db_alt_assignment_results.html",
            context={
                "results": view,
                "groups": groups,
                "results_url": results_url,
            },
            headers={"Vary": HTMX_VARY_HEADERS},
        )

    return _alt_page(
        request,
        context,
        tab="assignment",
        page_title="Database · Assignment queue",
        content_template="fragments/db_alt_assignment_content.html",
        extra={
            "results": view,
            "groups": groups,
            "results_url": results_url,
            "assignment_notice": assignment_notice,
        },
    )


@router.get(ALT_REPORTS, response_class=HTMLResponse)
def database_alt_reports(
    request: Request,
    days: int = 30,
    q: str = "",
    interest_name: str = "",
    interest_type: str = "",
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
):
    report_error = None
    status_code = 200
    try:
        report_request = ExpiringPoliciesReportRequest(days=days)
    except ValueError as exc:
        report_request = ExpiringPoliciesReportRequest()
        report_error = str(exc)
        status_code = 422
    row_limit = request.app.state.web_settings.report_sync_row_limit
    jobs_enabled = request.app.state.web_settings.report_jobs_enabled
    search_term = (q or "").strip()
    interest_name_term = (interest_name or "").strip()
    interest_type_term = (interest_type or "").strip()
    search_estimate = None
    with request.app.state.runtime.unit_of_work() as uow:
        reports = request.app.state.runtime.database_reports(uow.session)
        estimate = reports.estimate_expiring_policies_report(
            days=report_request.days,
            row_limit=row_limit,
        )
        customer_estimate = reports.estimate_customer_directory_report(row_limit=row_limit)
        full_db_estimate = reports.estimate_full_policy_database_report(row_limit=row_limit)
        additional_interest_estimate = reports.estimate_additional_interests_report(
            name=interest_name_term or None,
            interest_type=interest_type_term or None,
            row_limit=row_limit,
        )
        if search_term:
            try:
                search_estimate = reports.estimate_search_results_report(
                    search_term=search_term,
                    row_limit=row_limit,
                )
            except ValueError:
                search_term = ""
                search_estimate = None
    view = present_database_report_estimate(estimate)
    customer_view = present_customer_directory_report_estimate(
        customer_estimate,
        report_jobs_enabled=jobs_enabled,
    )
    full_db_view = present_full_policy_database_report_estimate(
        full_db_estimate,
        report_jobs_enabled=jobs_enabled,
    )
    search_view = present_search_results_report_estimate(
        search_estimate,
        search_term=search_term,
        row_limit=row_limit,
        report_jobs_enabled=jobs_enabled,
    )
    additional_interest_view = present_additional_interests_report_estimate(
        additional_interest_estimate,
    )
    shared_context = {
        "report": view,
        "customer_directory_report": customer_view,
        "full_policy_database_report": full_db_view,
        "search_results_report": search_view,
        "additional_interests_report": additional_interest_view,
        "report_error": report_error,
        "report_window_options": (30, 60, 90),
        "report_jobs_enabled": jobs_enabled,
        "report_job_idempotency_key": str(uuid4()),
        "customer_directory_job_idempotency_key": str(uuid4()),
        "full_policy_database_job_idempotency_key": str(uuid4()),
        "search_results_job_idempotency_key": str(uuid4()),
        "csrf_token": request.state.web_session.csrf_token,
    }
    if wants_partial_page(request):
        target = hx_target_id(request)
        if target == "additional-interest-report-estimate":
            return templates.TemplateResponse(
                request=request,
                name="fragments/database_additional_interests_estimate.html",
                context=shared_context,
                status_code=status_code,
                headers={"Vary": HTMX_VARY_HEADERS},
            )
        return templates.TemplateResponse(
            request=request,
            name="fragments/database_report_estimate.html",
            context=shared_context,
            status_code=status_code,
            headers={"Vary": HTMX_VARY_HEADERS},
        )

    return _alt_page(
        request,
        context,
        tab="reports",
        page_title="Database · Reports",
        content_template="fragments/db_alt_reports_content.html",
        extra=shared_context,
        status_code=status_code,
    )
