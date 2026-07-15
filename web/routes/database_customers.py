"""Read-only customer directory and detail for the Database workspace."""

from __future__ import annotations

from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from core.application.authorization import Capability
from core.application.context import RequestContext
from core.application.dto.customers import CustomerSearchQuery
from core.application.errors import (
    ApplicationValidationError,
    FieldError,
    ResourceNotFoundError,
)
from web.presenters.database import present_customer_detail, present_customer_results
from web.routes.shell import build_shell_context
from web.security.authorization import require_http_capability

router = APIRouter(tags=["policy-database"])
templates = Jinja2Templates(directory="web/templates")


@router.get("/database/customers", response_class=HTMLResponse)
def customer_list(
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
            page_size=25,
        )
    except ValueError as exc:
        raise ApplicationValidationError(
            "The customer search options are invalid.",
            field_errors=(FieldError("filters", str(exc)),),
        ) from exc
    with request.app.state.runtime.unit_of_work() as uow:
        result = request.app.state.runtime.portfolio(uow.session).list_customer_summaries(search)
    view = present_customer_results(result, search)
    if request.headers.get("HX-Request", "").lower() == "true":
        return templates.TemplateResponse(
            request=request,
            name="fragments/customer_results.html",
            context={"results": view},
        )
    shell = build_shell_context(request, context)
    shell.update(
        {
            "page_title": "Customers",
            "results": view,
            "active_database_tab": "customers",
            "customer_filter_options": (
                ("active", "Active customers"),
                ("all", "All customers"),
                ("orphans", "Orphans only"),
            ),
        }
    )
    return templates.TemplateResponse(
        request=request,
        name="pages/database_customers.html",
        context=shell,
    )


@router.get("/database/customers/{customer_id}", response_class=HTMLResponse)
def customer_detail(
    customer_id: int,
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
            page_size=25,
        )
    except ValueError as exc:
        raise ApplicationValidationError(
            "The customer return location is invalid.",
            field_errors=(FieldError("filters", str(exc)),),
        ) from exc
    with request.app.state.runtime.unit_of_work() as uow:
        detail = request.app.state.runtime.portfolio(uow.session).get_customer_detail_dto(customer_id)
    if detail is None:
        raise ResourceNotFoundError(
            "The requested customer no longer exists.",
            error_code="customer.not_found",
        )
    params = {
        "query": search.query,
        "filter": search.filter,
        "page": search.page,
    }
    encoded = urlencode(
        {
            key: value
            for key, value in params.items()
            if value not in {"", 1} and not (key == "filter" and value == "active")
        }
    )
    back_href = "/database/customers" + (f"?{encoded}" if encoded else "")
    shell = build_shell_context(request, context)
    shell.update(
        {
            "page_title": detail.full_name,
            "customer": present_customer_detail(detail, back_href=back_href),
            "active_database_tab": "customers",
        }
    )
    return templates.TemplateResponse(
        request=request,
        name="pages/customer_detail.html",
        context=shell,
    )
