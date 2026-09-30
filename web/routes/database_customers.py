"""Customer directory and conflict-safe identity writes for the Database workspace."""

from __future__ import annotations

from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from core.application.authorization import Capability
from core.application.context import RequestContext
from core.application.dto.customers import CUSTOMER_SORTS, CustomerDetail, CustomerSearchQuery
from core.application.errors import (
    ApplicationValidationError,
    FieldError,
    ResourceNotFoundError,
    StaleVersionError,
)
from web.htmx import HTMX_VARY_HEADERS, hx_target_id, wants_fragment_response, wants_partial_page
from web.presenters.database import (
    CustomerDetailView,
    present_customer_detail,
    present_customer_ledger,
    present_customer_preview,
)
from web.routes.shell import build_shell_context
from web.security.authorization import require_http_capability
from web.view_preferences import (
    CUSTOMER_VIEW_COOKIE,
    has_explicit_view_params,
    read_view_preferences,
    remember_view_preferences,
)

router = APIRouter(tags=["policy-database"])
templates = Jinja2Templates(directory="web/templates")


def _list_query_parts(
    query: str, filter_value: str, page: int, sort: str = "name_asc"
) -> tuple[CustomerSearchQuery, str, str]:
    try:
        search = CustomerSearchQuery(
            query=query,
            filter=filter_value,
            page=page,
            page_size=25,
            sort=sort,
        )
    except ValueError as exc:
        raise ApplicationValidationError(
            "The customer return location is invalid.",
            field_errors=(FieldError("filters", str(exc)),),
        ) from exc
    params = {
        "query": search.query,
        "filter": search.filter,
        "sort": search.sort,
        "page": search.page,
    }
    encoded = urlencode(
        {
            key: value
            for key, value in params.items()
            if value not in {"", 1}
            and not (key == "filter" and value == "active")
            and not (key == "sort" and value == "name_asc")
        }
    )
    back_href = "/database/customers" + (f"?{encoded}" if encoded else "")
    return search, encoded, back_href


def _tenant_id(context: RequestContext) -> int:
    tenant_id = context.tenant_id
    if tenant_id is None or int(tenant_id) < 1:
        raise ApplicationValidationError(
            "Customer details require trusted tenant context.",
            field_errors=(FieldError("tenant", "Trusted tenant context is required."),),
        )
    return int(tenant_id)


def _load_customer_detail(
    request: Request, context: RequestContext, customer_id: int
) -> CustomerDetail:
    with request.app.state.runtime.unit_of_work() as uow:
        detail = request.app.state.runtime.portfolio(uow.session).get_customer_detail_dto(
            customer_id, tenant_id=_tenant_id(context)
        )
    if detail is None:
        raise ResourceNotFoundError(
            "The requested customer no longer exists.",
            error_code="customer.not_found",
        )
    return detail


def _present(
    context: RequestContext,
    detail: CustomerDetail,
    *,
    back_href: str,
    list_query: str,
    identity_message: str | None = None,
    identity_message_tone: str = "neutral",
    identity_errors: dict[str, str] | None = None,
    personal_name_value: str = "",
    entity_name_value: str = "",
    entity_type_value: str = "business",
    identity_action: str = "",
) -> CustomerDetailView:
    return present_customer_detail(
        detail,
        can_compose=context.has_capability(Capability.COI_COMPOSE),
        identity_action=identity_action,
        back_href=back_href,
        list_query=list_query,
        identity_message=identity_message,
        identity_message_tone=identity_message_tone,
        identity_errors=identity_errors,
        personal_name_value=personal_name_value,
        entity_name_value=entity_name_value,
        entity_type_value=entity_type_value,
    )


def _render_customer_response(
    request: Request,
    context: RequestContext,
    customer: CustomerDetailView,
    *,
    status_code: int = 200,
) -> HTMLResponse:
    if wants_fragment_response(request):
        return templates.TemplateResponse(
            request=request,
            name="fragments/customer_identity.html",
            context={
                "customer": customer,
                "csrf_token": request.state.web_session.csrf_token,
                # A repaired name also changes the hero and clears the review banner.
                "identity_oob": True,
            },
            status_code=status_code,
            headers={"Vary": HTMX_VARY_HEADERS},
        )
    shell = build_shell_context(request, context)
    shell.update(
        {
            "page_title": customer.full_name,
            "customer": customer,
            "active_database_tab": "customers",
        }
    )
    return templates.TemplateResponse(
        request=request,
        name="pages/customer_detail.html",
        context=shell,
        status_code=status_code,
        headers={"Vary": HTMX_VARY_HEADERS},
    )


def _parse_expected_version(raw: str) -> tuple[int, dict[str, str]]:
    errors: dict[str, str] = {}
    try:
        expected_version = int(str(raw or ""))
        if expected_version < 1:
            raise ValueError
    except ValueError:
        errors["version"] = "The customer version is invalid. Reload and try again."
        return 0, errors
    return expected_version, errors


_CUSTOMER_LIST_PARAMS = frozenset({"query", "filter", "sort", "page"})
_CUSTOMER_VIEW_PREFERENCES = {"sort": CUSTOMER_SORTS}


@router.get("/database/customers", response_class=HTMLResponse)
def customer_list(
    request: Request,
    query: str = "",
    filter: str = "active",
    sort: str = "name_asc",
    page: int = 1,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
):
    if not has_explicit_view_params(request, _CUSTOMER_LIST_PARAMS):
        sort = read_view_preferences(request, CUSTOMER_VIEW_COOKIE, _CUSTOMER_VIEW_PREFERENCES).get(
            "sort", sort
        )
    try:
        search = CustomerSearchQuery(
            query=query,
            filter=filter,
            sort=sort,
            page=page,
            page_size=25,
        )
    except ValueError as exc:
        raise ApplicationValidationError(
            "The customer search options are invalid.",
            field_errors=(FieldError("filters", str(exc)),),
        ) from exc
    with request.app.state.runtime.unit_of_work() as uow:
        portfolio = request.app.state.runtime.portfolio(uow.session)
        result = portfolio.list_customer_summaries(search)
        counts = portfolio.count_customer_segments(search.query)
    view = present_customer_ledger(result, search, counts)
    page_context = {
        "customers": view,
        "active_database_tab": "customers",
        "database_tab_target": True,
    }
    if wants_partial_page(request) and hx_target_id(request) == "database-page-content":
        response = templates.TemplateResponse(
            request=request,
            name="fragments/database_tab_response.html",
            context={
                **page_context,
                "database_content_template": "fragments/database_customers_content.html",
                "database_tab_oob": True,
            },
            headers={"Vary": HTMX_VARY_HEADERS},
        )
    elif wants_partial_page(request):
        response = templates.TemplateResponse(
            request=request,
            name="fragments/customer_ledger_response.html",
            context=page_context,
            headers={"Vary": HTMX_VARY_HEADERS},
        )
    else:
        shell = build_shell_context(request, context)
        shell.update({"page_title": "Customers", **page_context})
        response = templates.TemplateResponse(
            request=request,
            name="pages/database_customers.html",
            context=shell,
            headers={"Vary": HTMX_VARY_HEADERS},
        )
    remember_view_preferences(
        response, CUSTOMER_VIEW_COOKIE, {"sort": search.sort}, request.app.state.web_settings
    )
    return response


@router.get("/database/customers/{customer_id}/preview", response_class=HTMLResponse)
def customer_preview(
    customer_id: int,
    request: Request,
    query: str = "",
    filter: str = "active",
    sort: str = "name_asc",
    page: int = 1,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
):
    _search, encoded, _back_href = _list_query_parts(query, filter, page, sort)
    detail = _load_customer_detail(request, context, customer_id)
    return templates.TemplateResponse(
        request=request,
        name="fragments/customer_ledger_preview.html",
        context={"preview": present_customer_preview(detail, list_state=encoded)},
        headers={"Vary": HTMX_VARY_HEADERS},
    )


@router.get("/database/customers/{customer_id}", response_class=HTMLResponse)
def customer_detail(
    customer_id: int,
    request: Request,
    query: str = "",
    filter: str = "active",
    sort: str = "name_asc",
    page: int = 1,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
):
    _search, encoded, back_href = _list_query_parts(query, filter, page, sort)
    detail = _load_customer_detail(request, context, customer_id)
    return _render_customer_response(
        request,
        context,
        _present(context, detail, back_href=back_href, list_query=encoded),
    )


@router.post("/database/customers/{customer_id}/personal-name", response_class=HTMLResponse)
def repair_customer_personal_name(
    customer_id: int,
    request: Request,
    version: str = Form(""),
    full_name: str = Form(""),
    query: str = "",
    filter: str = "active",
    sort: str = "name_asc",
    page: int = 1,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    _search, encoded, back_href = _list_query_parts(query, filter, page, sort)
    expected_version, errors = _parse_expected_version(version)
    if errors:
        detail = _load_customer_detail(request, context, customer_id)
        return _render_customer_response(
            request,
            context,
            _present(
                context,
                detail,
                identity_action="personal_name",
                back_href=back_href,
                list_query=encoded,
                identity_message="Correct the highlighted fields.",
                identity_message_tone="error",
                identity_errors=errors,
                personal_name_value=full_name,
            ),
            status_code=422,
        )
    try:
        with request.app.state.runtime.unit_of_work() as uow:
            request.app.state.runtime.identity(
                uow.session,
                actor=context.actor,
            ).repair_customer_personal_name(
                customer_id,
                full_name,
                expected_version,
            )
            uow.commit()
    except StaleVersionError:
        detail = _load_customer_detail(request, context, customer_id)
        return _render_customer_response(
            request,
            context,
            _present(
                context,
                detail,
                identity_action="personal_name",
                back_href=back_href,
                list_query=encoded,
                identity_message="This customer changed after you opened it. Reload and try again.",
                identity_message_tone="error",
                identity_errors={
                    "version": "This customer changed after you opened it. Reload and try again."
                },
                personal_name_value=full_name,
            ),
            status_code=409,
        )
    except ApplicationValidationError as exc:
        detail = _load_customer_detail(request, context, customer_id)
        field_errors = {item.field: item.message for item in exc.field_errors}
        return _render_customer_response(
            request,
            context,
            _present(
                context,
                detail,
                identity_action="personal_name",
                back_href=back_href,
                list_query=encoded,
                identity_message=exc.detail,
                identity_message_tone="error",
                identity_errors=field_errors,
                personal_name_value=full_name,
            ),
            status_code=422,
        )
    detail = _load_customer_detail(request, context, customer_id)
    return _render_customer_response(
        request,
        context,
        _present(
            context,
            detail,
            identity_action="personal_name",
            back_href=back_href,
            list_query=encoded,
            identity_message="Personal name updated.",
            identity_message_tone="success",
        ),
    )


@router.post("/database/customers/{customer_id}/entities", response_class=HTMLResponse)
def add_customer_alternate_entity(
    customer_id: int,
    request: Request,
    version: str = Form(""),
    entity_name: str = Form(""),
    entity_type: str = Form("business"),
    query: str = "",
    filter: str = "active",
    sort: str = "name_asc",
    page: int = 1,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    _search, encoded, back_href = _list_query_parts(query, filter, page, sort)
    expected_version, errors = _parse_expected_version(version)
    if errors:
        detail = _load_customer_detail(request, context, customer_id)
        return _render_customer_response(
            request,
            context,
            _present(
                context,
                detail,
                identity_action="entities",
                back_href=back_href,
                list_query=encoded,
                identity_message="Correct the highlighted fields.",
                identity_message_tone="error",
                identity_errors=errors,
                entity_name_value=entity_name,
                entity_type_value=entity_type,
            ),
            status_code=422,
        )
    try:
        with request.app.state.runtime.unit_of_work() as uow:
            request.app.state.runtime.identity(
                uow.session,
                actor=context.actor,
            ).add_customer_alternate_entity(
                customer_id,
                entity_name,
                entity_type,
                expected_version,
            )
            uow.commit()
    except StaleVersionError:
        detail = _load_customer_detail(request, context, customer_id)
        return _render_customer_response(
            request,
            context,
            _present(
                context,
                detail,
                identity_action="entities",
                back_href=back_href,
                list_query=encoded,
                identity_message="This customer changed after you opened it. Reload and try again.",
                identity_message_tone="error",
                identity_errors={
                    "version": "This customer changed after you opened it. Reload and try again."
                },
                entity_name_value=entity_name,
                entity_type_value=entity_type,
            ),
            status_code=409,
        )
    except ApplicationValidationError as exc:
        detail = _load_customer_detail(request, context, customer_id)
        field_errors = {item.field: item.message for item in exc.field_errors}
        return _render_customer_response(
            request,
            context,
            _present(
                context,
                detail,
                identity_action="entities",
                back_href=back_href,
                list_query=encoded,
                identity_message=exc.detail,
                identity_message_tone="error",
                identity_errors=field_errors,
                entity_name_value=entity_name,
                entity_type_value=entity_type,
            ),
            status_code=422,
        )
    detail = _load_customer_detail(request, context, customer_id)
    return _render_customer_response(
        request,
        context,
        _present(
            context,
            detail,
            identity_action="entities",
            back_href=back_href,
            list_query=encoded,
            identity_message="Alternate entity added.",
            identity_message_tone="success",
        ),
    )
