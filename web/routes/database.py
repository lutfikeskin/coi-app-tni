"""Read-only, server-paginated policy database workspace."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from core.application.authorization import Capability
from core.application.context import RequestContext
from core.application.dto.policies import PolicySearchQuery
from core.application.errors import ApplicationValidationError, FieldError, ResourceNotFoundError
from web.presenters.database import present_policy_detail, present_policy_results
from web.routes.shell import build_shell_context
from web.security.authorization import require_http_capability

router = APIRouter(tags=["policy-database"])
templates = Jinja2Templates(directory="web/templates")


@router.get("/database")
def database_root():
    return RedirectResponse("/database/policies", status_code=303)


@router.get("/database/policies", response_class=HTMLResponse)
def policy_list(
    request: Request,
    query: str = "",
    status: str = "",
    sort: str = "updated_desc",
    page: int = 1,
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
        result = request.app.state.runtime.portfolio(uow.session).list_policy_summaries(search)
    view = present_policy_results(result, search)
    results_url = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    if request.headers.get("HX-Request", "").lower() == "true":
        return templates.TemplateResponse(
            request=request,
            name="fragments/policy_results.html",
            context={"results": view, "results_url": results_url},
        )

    shell = build_shell_context(request, context)
    shell.update(
        {
            "page_title": "Database",
            "results": view,
            "results_url": results_url,
            "status_options": (
                ("", "All statuses"),
                ("active", "Active"),
                ("future", "Future"),
                ("expired", "Expired"),
                ("canceled", "Canceled"),
                ("non_renewed", "Non-renewed"),
                ("replaced", "Replaced"),
            ),
            "sort_options": (
                ("updated_desc", "Recently updated"),
                ("policy_number_asc", "Policy number"),
                ("insured_name_asc", "Insured name"),
                ("expiration_asc", "Expiration date"),
            ),
        }
    )
    return templates.TemplateResponse(
        request=request,
        name="pages/database_policies.html",
        context=shell,
    )


@router.get("/database/policies/{policy_id}", response_class=HTMLResponse)
def policy_detail(
    policy_id: int,
    request: Request,
    back: str = "/database/policies",
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
):
    with request.app.state.runtime.unit_of_work() as uow:
        detail = request.app.state.runtime.portfolio(uow.session).get_policy_detail_dto(policy_id)
    if detail is None:
        raise ResourceNotFoundError(
            "The requested policy no longer exists.",
            error_code="policy.not_found",
        )
    back_href = back if back.startswith("/database/policies") and not back.startswith("//") else "/database/policies"
    shell = build_shell_context(request, context)
    shell.update(
        {
            "page_title": detail.policy_number,
            "detail": present_policy_detail(detail, back_href=back_href),
        }
    )
    return templates.TemplateResponse(
        request=request,
        name="pages/policy_detail.html",
        context=shell,
    )
