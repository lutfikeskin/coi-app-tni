"""Customer directory and conflict-safe identity writes for the Database workspace."""

from __future__ import annotations

from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from core.application.authorization import Capability
from core.application.context import RequestContext
from core.application.dto.customers import CustomerDetail, CustomerSearchQuery
from core.application.errors import (
    ApplicationValidationError,
    FieldError,
    ResourceNotFoundError,
    StaleVersionError,
)
from web.presenters.database import CustomerDetailView, present_customer_detail, present_customer_results
from web.routes.shell import build_shell_context
from web.htmx import HTMX_VARY_HEADERS, hx_target_id, wants_fragment_response, wants_partial_page
from web.security.authorization import require_http_capability

router = APIRouter(tags=["policy-database"])
templates = Jinja2Templates(directory="web/templates")


def _list_query_parts(query: str, filter_value: str, page: int) -> tuple[CustomerSearchQuery, str, str]:
    try:
        search = CustomerSearchQuery(
            query=query,
            filter=filter_value,
            page=page,
            page_size=25,
        )
    except ValueError as exc:
        raise ApplicationValidationError(
            "The customer return location is invalid.",
            field_errors=(FieldError("filters", str(exc)),),
        ) from exc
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
    return search, encoded, back_href


def _load_customer_detail(request: Request, customer_id: int) -> CustomerDetail:
    with request.app.state.runtime.unit_of_work() as uow:
        detail = request.app.state.runtime.portfolio(uow.session).get_customer_detail_dto(customer_id)
    if detail is None:
        raise ResourceNotFoundError(
            "The requested customer no longer exists.",
            error_code="customer.not_found",
        )
    return detail


def _present(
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
) -> CustomerDetailView:
    return present_customer_detail(
        detail,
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
            context={"customer": customer, "csrf_token": request.state.web_session.csrf_token},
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
    if (
        wants_partial_page(request)
        and hx_target_id(request) == "database-page-content"
    ):
        return templates.TemplateResponse(
            request=request,
            name="fragments/database_tab_response.html",
            context={
                "database_content_template": "fragments/database_customers_content.html",
                "database_tab_oob": True,
                "database_tab_target": True,
                "active_database_tab": "customers",
                "results": view,
                "customer_filter_options": (
                    ("active", "Active customers"),
                    ("all", "All customers"),
                    ("orphans", "Orphans only"),
                ),
            },
            headers={"Vary": HTMX_VARY_HEADERS},
        )
    if wants_partial_page(request):
        return templates.TemplateResponse(
            request=request,
            name="fragments/customer_results.html",
            context={"results": view},
            headers={"Vary": HTMX_VARY_HEADERS},
        )
    shell = build_shell_context(request, context)
    shell.update(
        {
            "page_title": "Customers",
            "results": view,
            "active_database_tab": "customers",
            "database_tab_target": True,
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
        headers={"Vary": HTMX_VARY_HEADERS},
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
    _search, encoded, back_href = _list_query_parts(query, filter, page)
    detail = _load_customer_detail(request, customer_id)
    return _render_customer_response(
        request,
        context,
        _present(detail, back_href=back_href, list_query=encoded),
    )


@router.post("/database/customers/{customer_id}/personal-name", response_class=HTMLResponse)
def repair_customer_personal_name(
    customer_id: int,
    request: Request,
    version: str = Form(""),
    full_name: str = Form(""),
    query: str = "",
    filter: str = "active",
    page: int = 1,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    _search, encoded, back_href = _list_query_parts(query, filter, page)
    expected_version, errors = _parse_expected_version(version)
    if errors:
        detail = _load_customer_detail(request, customer_id)
        return _render_customer_response(
            request,
            context,
            _present(
                detail,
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
        detail = _load_customer_detail(request, customer_id)
        return _render_customer_response(
            request,
            context,
            _present(
                detail,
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
        detail = _load_customer_detail(request, customer_id)
        field_errors = {item.field: item.message for item in exc.field_errors}
        return _render_customer_response(
            request,
            context,
            _present(
                detail,
                back_href=back_href,
                list_query=encoded,
                identity_message=exc.detail,
                identity_message_tone="error",
                identity_errors=field_errors,
                personal_name_value=full_name,
            ),
            status_code=422,
        )
    detail = _load_customer_detail(request, customer_id)
    return _render_customer_response(
        request,
        context,
        _present(
            detail,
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
    page: int = 1,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    _search, encoded, back_href = _list_query_parts(query, filter, page)
    expected_version, errors = _parse_expected_version(version)
    if errors:
        detail = _load_customer_detail(request, customer_id)
        return _render_customer_response(
            request,
            context,
            _present(
                detail,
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
        detail = _load_customer_detail(request, customer_id)
        return _render_customer_response(
            request,
            context,
            _present(
                detail,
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
        detail = _load_customer_detail(request, customer_id)
        field_errors = {item.field: item.message for item in exc.field_errors}
        return _render_customer_response(
            request,
            context,
            _present(
                detail,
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
    detail = _load_customer_detail(request, customer_id)
    return _render_customer_response(
        request,
        context,
        _present(
            detail,
            back_href=back_href,
            list_query=encoded,
            identity_message="Alternate entity added.",
            identity_message_tone="success",
        ),
    )
