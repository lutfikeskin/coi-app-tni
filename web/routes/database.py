"""Policy database workspace: search, detail, collections, and deletion."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from urllib.parse import parse_qsl, urlencode, urlsplit
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from core.application.authorization import Capability, require_capability
from core.application.context import RequestContext
from core.application.dto.policies import (
    ASSIGNMENT_REASONS,
    POLICY_SORTS,
    PolicyFilters,
    PolicySearchQuery,
)
from core.application.errors import (
    ApplicationValidationError,
    FieldError,
    PayloadTooLargeError,
    ResourceNotFoundError,
    StaleVersionError,
)
from core.application.policy_cancellations import PolicyCancellationService
from core.application.policy_collection_edits import (
    coverage_edit_blocker,
    eligible_coverage_vins,
    form_items,
    parse_coverage_rows,
    parse_driver_rows,
    parse_interest_rows,
    parse_vehicle_rows,
)
from core.database import Policy as PolicyModel
from core.platform.bitrix_config import bitrix_portal_url
from web.htmx import HTMX_VARY_HEADERS, hx_target_id, wants_fragment_response, wants_partial_page
from web.presenters.database import (
    ASSIGNMENT_DEFAULT_SORT,
    ASSIGNMENT_QUEUE_PATH,
    POLICY_DEFAULT_SORT,
    AssignmentCandidateView,
    present_assignment_groups,
    present_assignment_ledger,
    present_certificates,
    present_coverage_editor,
    present_customer_assignment,
    present_driver_editor,
    present_interest_editor,
    present_policy_delete,
    present_policy_delete_link,
    present_policy_detail,
    present_policy_editor,
    present_policy_history,
    present_policy_ledger,
    present_policy_preview,
    present_vehicle_editor,
)
from web.presenters.policy_cancellations import present_policy_cancellation
from web.routes.shell import build_shell_context
from web.security.authorization import require_http_capability
from web.view_preferences import (
    POLICY_VIEW_COOKIE,
    has_explicit_view_params,
    read_view_preferences,
    remember_view_preferences,
)

router = APIRouter(tags=["policy-database"])
templates = Jinja2Templates(directory="web/templates")

_ASSIGNMENT_QUEUE_BACK_KEYS = frozenset({"query", "reason", "sort", "page"})
_POLICY_LIST_PARAMS = frozenset({"query", "q", "policy_type", "status", "sort", "page", "group"})
_POLICY_DETAIL_BACK_QUERY_KEYS = {
    "/database/policies": _POLICY_LIST_PARAMS,
    ASSIGNMENT_QUEUE_PATH: _ASSIGNMENT_QUEUE_BACK_KEYS,
}


def _safe_assignment_queue_pairs(pairs: list[tuple[str, str]]) -> bool:
    """Queue list state: known keys, each at most once, and a positive page."""
    keys = [key for key, _ in pairs]
    if len(keys) != len(set(keys)) or not set(keys) <= _ASSIGNMENT_QUEUE_BACK_KEYS:
        return False
    page = dict(pairs).get("page")
    if page is None:
        return True
    try:
        return int(page) >= 1
    except ValueError:
        return False


def _safe_extraction_review_back_href(path: str) -> str | None:
    """Allow return only to a Process Policies extraction review page."""
    prefix = "/policies/process/jobs/"
    suffix = "/review"
    if not path.startswith(prefix) or not path.endswith(suffix):
        return None
    raw_uuid = path[len(prefix) : -len(suffix)]
    try:
        parsed_uuid = UUID(raw_uuid)
    except ValueError:
        return None
    if str(parsed_uuid) != raw_uuid.lower():
        return None
    return f"{prefix}{raw_uuid}/review"


def _safe_policy_detail_back_href(back: str) -> str:
    """Allow local database-list or extraction-review return URLs only."""
    default = "/database/policies"
    try:
        parsed = urlsplit(back)
    except ValueError:
        return default
    if parsed.scheme or parsed.netloc or parsed.fragment:
        return default
    review_back = _safe_extraction_review_back_href(parsed.path)
    if review_back is not None:
        if parsed.query:
            return default
        return review_back
    allowed_keys = _POLICY_DETAIL_BACK_QUERY_KEYS.get(parsed.path)
    if allowed_keys is None:
        return default
    pairs = parse_qsl(parsed.query, keep_blank_values=True)
    if any(key not in allowed_keys for key, _ in pairs):
        return default
    if parsed.path == ASSIGNMENT_QUEUE_PATH and not _safe_assignment_queue_pairs(pairs):
        return default
    return parsed.path + (f"?{urlencode(pairs)}" if pairs else "")


def _safe_assignment_back_href(back: str) -> str:
    """Allow return only to the assignment queue list."""
    default = ASSIGNMENT_QUEUE_PATH
    parsed = urlsplit(back)
    if parsed.scheme or parsed.netloc or parsed.fragment:
        return default
    if parsed.path != ASSIGNMENT_QUEUE_PATH:
        return default
    pairs = parse_qsl(parsed.query, keep_blank_values=True)
    if not _safe_assignment_queue_pairs(pairs):
        return default
    return parsed.path + (f"?{urlencode(pairs)}" if pairs else "")


def _parse_optional_id(raw: str, *, field: str) -> tuple[int | None, str | None]:
    value = (raw or "").strip()
    if not value:
        return None, None
    try:
        parsed = int(value)
    except ValueError:
        return None, f"Choose a valid {field}."
    if parsed < 1:
        return None, f"Choose a valid {field}."
    return parsed, None


@router.get("/database")
def database_root():
    return RedirectResponse("/database/policies", status_code=303)


@router.get(ASSIGNMENT_QUEUE_PATH, response_class=HTMLResponse)
def needs_customer_assignment_list(
    request: Request,
    page: int = 1,
    query: str = "",
    reason: str = "",
    sort: str = ASSIGNMENT_DEFAULT_SORT,
    assigned: str = "",
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
):
    reason = reason if reason in ASSIGNMENT_REASONS else ""
    try:
        search = PolicySearchQuery(query=query, sort=sort, page=page, page_size=25)
    except ValueError as exc:
        raise ApplicationValidationError(
            "The assignment queue options are invalid.",
            field_errors=(FieldError("filters", str(exc)),),
        ) from exc

    with request.app.state.runtime.unit_of_work() as uow:
        portfolio = request.app.state.runtime.portfolio(uow.session, actor=context.actor)
        result = portfolio.list_needs_customer_assignment(search, reason=reason)
        if not result.items and search.page > 1 and result.total_items:
            # The page emptied (an assignment left the queue); show the last one instead.
            search = replace(search, page=result.total_pages)
            result = portfolio.list_needs_customer_assignment(search, reason=reason)
        counts = portfolio.count_needs_customer_assignment_reasons(search.query)
        # Groups span the whole queue, so they lead its unfiltered first page only.
        show_groups = search.page == 1 and not (search.query or reason)
        groups_raw = portfolio.list_needs_customer_assignment_grouped() if show_groups else ()
    view = present_assignment_ledger(
        result,
        search,
        counts,
        reason=reason,
        bitrix_portal_url=bitrix_portal_url(request.app.state.runtime.settings),
    )
    page_context = {
        "ledger": view,
        "groups": present_assignment_groups(groups_raw),
        "results_url": view.href,
        "assignment_notice": (
            "Customer assigned. That policy left the queue."
            if assigned.strip().lower() in {"1", "true", "yes"}
            else None
        ),
        "can_manage_bitrix": context.has_capability(Capability.BITRIX_MANAGE),
        "active_database_tab": "needs_customer_assignment",
        "database_tab_target": True,
    }
    if wants_partial_page(request) and hx_target_id(request) == "database-page-content":
        return templates.TemplateResponse(
            request=request,
            name="fragments/database_tab_response.html",
            context={
                **page_context,
                "database_content_template": "fragments/database_assignment_content.html",
                "database_tab_oob": True,
            },
            headers={"Vary": HTMX_VARY_HEADERS},
        )
    if wants_partial_page(request):
        return templates.TemplateResponse(
            request=request,
            name="fragments/assignment_ledger_response.html",
            context=page_context,
            headers={"Vary": HTMX_VARY_HEADERS},
        )

    shell = build_shell_context(request, context)
    shell.update({"page_title": "Needs customer assignment", **page_context})
    return templates.TemplateResponse(
        request=request,
        name="pages/database_needs_customer_assignment.html",
        context=shell,
        headers={"Vary": HTMX_VARY_HEADERS},
    )


def _render_customer_assignment(
    request: Request,
    context: RequestContext,
    assignment,
    *,
    status_code: int = 200,
):
    shell = build_shell_context(request, context)
    shell.update(
        {
            "page_title": f"Assign customer · {assignment.policy_number}",
            "assignment": assignment,
            "active_database_tab": "needs_customer_assignment",
            "csrf_token": request.state.web_session.csrf_token,
        }
    )
    return templates.TemplateResponse(
        request=request,
        name="pages/database_customer_assignment.html",
        context=shell,
        status_code=status_code,
        headers={"Vary": HTMX_VARY_HEADERS},
    )


@router.get("/database/needs-customer-assignment/{policy_id}", response_class=HTMLResponse)
def needs_customer_assignment_detail(
    policy_id: int,
    request: Request,
    back: str = "/database/needs-customer-assignment",
    customer_q: str = "",
    account_q: str = "",
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    back_href = _safe_assignment_back_href(back)
    tenant_id = context.tenant_id
    if tenant_id is None or int(tenant_id) < 1:
        raise ApplicationValidationError(
            "Assignment requires trusted tenant context.",
            field_errors=(FieldError("tenant", "Trusted tenant context is required."),),
        )
    with request.app.state.runtime.unit_of_work() as uow:
        portfolio = request.app.state.runtime.portfolio(uow.session, actor=context.actor)
        assignment_context = portfolio.get_customer_assignment_context(
            policy_id, tenant_id=int(tenant_id)
        )
        if assignment_context is None:
            raise ResourceNotFoundError(
                "The requested policy no longer exists.",
                error_code="policy.not_found",
            )
        if assignment_context.customer_id is not None:
            return RedirectResponse(f"/database/policies/{policy_id}", status_code=303)
        customer_candidates = portfolio.search_assignment_customer_candidates(
            customer_q, tenant_id=int(tenant_id), limit=10
        )
        account_candidates = portfolio.search_assignment_account_candidates(
            account_q, tenant_id=int(tenant_id), limit=10
        )
    view = present_customer_assignment(
        assignment_context,
        back_href=back_href,
        idempotency_key=str(uuid4()),
        customer_candidates=customer_candidates,
        account_candidates=account_candidates,
        customer_query=customer_q.strip(),
        account_query=account_q.strip(),
    )
    return _render_customer_assignment(request, context, view)


@router.post("/database/needs-customer-assignment/{policy_id}", response_class=HTMLResponse)
def needs_customer_assignment_resolve(
    policy_id: int,
    request: Request,
    version: str = Form(...),
    idempotency_key: str = Form(...),
    customer_id: str = Form(""),
    account_id: str = Form(""),
    customer_q: str = Form(""),
    account_q: str = Form(""),
    new_customer_first_name: str = Form(""),
    new_customer_last_name: str = Form(""),
    create_separate_account: str = Form(""),
    back: str = Form("/database/needs-customer-assignment"),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    back_href = _safe_assignment_back_href(back)
    errors: dict[str, str] = {}
    try:
        expected_version = int(version)
        if expected_version < 1:
            raise ValueError
    except ValueError:
        expected_version = 0
        errors["version"] = "The policy version is invalid. Reload and try again."
    key = (idempotency_key or "").strip()
    if not key or len(key) > 128:
        errors["idempotency_key"] = "A valid idempotency key is required."
        key = str(uuid4())
    selected_customer_id, customer_error = _parse_optional_id(customer_id, field="customer")
    selected_account_id, account_error = _parse_optional_id(account_id, field="account")
    first_name = new_customer_first_name.strip()
    last_name = new_customer_last_name.strip()
    creating_person = bool(first_name or last_name)
    create_separate = create_separate_account.strip().lower() in {"1", "true", "on", "yes"}
    if customer_error:
        errors["customer_id"] = customer_error
    if account_error:
        errors["account_id"] = account_error
    if creating_person and selected_customer_id is not None:
        errors["customer_id"] = "Choose either an existing customer or create a new person."
    if create_separate and selected_account_id is not None:
        errors["account_id"] = "Choose either an existing account or create a separate account."
    if creating_person and (not first_name or not last_name):
        errors["new_customer_first_name"] = "First name and last name are required."
        errors["new_customer_last_name"] = "First name and last name are required."
    if (
        not creating_person
        and selected_customer_id is None
        and selected_account_id is None
        and not create_separate
    ):
        errors["customer_id"] = (
            "Select a servicing customer, a commercial account, or an explicit create action."
        )

    tenant_id = context.tenant_id
    if tenant_id is None or int(tenant_id) < 1:
        errors["tenant"] = "Assignment requires trusted tenant context."

    def _reload_view(*, message: str | None = None, status_code: int = 422):
        with request.app.state.runtime.unit_of_work() as uow:
            portfolio = request.app.state.runtime.portfolio(uow.session, actor=context.actor)
            assignment_context = portfolio.get_customer_assignment_context(
                policy_id, tenant_id=int(tenant_id) if tenant_id is not None else 0
            )
            if assignment_context is None:
                raise ResourceNotFoundError(
                    "The requested policy no longer exists.",
                    error_code="policy.not_found",
                )
            reload_tenant = (
                int(tenant_id) if tenant_id is not None and int(tenant_id) >= 1 else None
            )
            customer_candidates = (
                portfolio.search_assignment_customer_candidates(
                    customer_q, tenant_id=reload_tenant, limit=10
                )
                if reload_tenant is not None
                else ()
            )
            account_candidates = (
                portfolio.search_assignment_account_candidates(
                    account_q, tenant_id=reload_tenant, limit=10
                )
                if reload_tenant is not None
                else ()
            )
        view = present_customer_assignment(
            assignment_context,
            back_href=back_href,
            idempotency_key=key,
            customer_candidates=customer_candidates,
            account_candidates=account_candidates,
            customer_query=customer_q.strip(),
            account_query=account_q.strip(),
            selected_customer_id=str(selected_customer_id or ""),
            selected_account_id=str(selected_account_id or ""),
            create_first_name=first_name,
            create_last_name=last_name,
            create_separate_account=create_separate,
            message=message,
            errors=errors,
        )
        return _render_customer_assignment(request, context, view, status_code=status_code)

    if errors:
        return _reload_view(message="Correct the highlighted fields.")

    try:
        with request.app.state.runtime.unit_of_work() as uow:
            request.app.state.runtime.identity(
                uow.session,
                actor=context.actor,
            ).resolve_customer_assignment(
                policy_id=policy_id,
                customer_id=selected_customer_id,
                account_id=selected_account_id,
                expected_version=expected_version,
                idempotency_key=key,
                tenant_id=int(tenant_id),
                correlation_id=context.correlation_id,
                create_first_name=first_name,
                create_last_name=last_name,
                create_separate_account=create_separate,
            )
            uow.commit()
    except ResourceNotFoundError:
        raise
    except StaleVersionError as exc:
        errors["version"] = str(exc)
        return _reload_view(
            message="This policy changed after you opened it. Reload and try again.",
            status_code=409,
        )
    except ValueError as exc:
        message = str(exc)
        lowered = message.lower()
        if "Idempotency" in message:
            errors["idempotency_key"] = message
        elif "first and last" in lowered or "person/contact" in lowered:
            errors["new_customer_first_name"] = message
            errors["new_customer_last_name"] = message
        elif "customer" in lowered:
            errors["customer_id"] = message
        elif "account" in lowered or "master" in lowered:
            errors["account_id"] = message
        else:
            errors["form"] = message
        return _reload_view(message=message)

    # Back to the queue as the operator left it: search, filter, sort, and page.
    return RedirectResponse(
        back_href + ("&" if "?" in back_href else "?") + "assigned=1",
        status_code=303,
    )


@router.get(
    "/database/needs-customer-assignment/group/{group_key:path}", response_class=HTMLResponse
)
def needs_customer_assignment_group_detail(
    group_key: str,
    request: Request,
    customer_q: str = "",
    account_q: str = "",
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    tenant_id = context.tenant_id
    if tenant_id is None or int(tenant_id) < 1:
        raise ApplicationValidationError(
            "Assignment requires trusted tenant context.",
            field_errors=(FieldError("tenant", "Trusted tenant context is required."),),
        )
    with request.app.state.runtime.unit_of_work() as uow:
        portfolio = request.app.state.runtime.portfolio(uow.session, actor=context.actor)
        groups = portfolio.list_needs_customer_assignment_grouped()
        target = None
        for g in groups:
            if g.group_key == group_key:
                target = g
                break
        if target is None:
            raise ResourceNotFoundError(
                "This assignment group no longer exists.",
                error_code="assignment_group.not_found",
            )
        customer_candidates = portfolio.search_assignment_customer_candidates(
            customer_q, tenant_id=int(tenant_id), limit=10
        )
        account_candidates = portfolio.search_assignment_account_candidates(
            account_q, tenant_id=int(tenant_id), limit=10
        )
    group_view = present_assignment_groups((target,))[0]
    shell = build_shell_context(request, context)
    shell.update(
        {
            "page_title": f"Bulk assign · {target.display_name}",
            "group": group_view,
            "customer_candidates": tuple(
                AssignmentCandidateView(
                    id=c.id,
                    label=c.label,
                    secondary=c.secondary or f"Customer #{c.id}",
                    select_value=str(c.id),
                )
                for c in customer_candidates
            ),
            "account_candidates": tuple(
                AssignmentCandidateView(
                    id=c.id,
                    label=c.label,
                    secondary=c.secondary or f"Account #{c.id}",
                    select_value=str(c.id),
                )
                for c in account_candidates
            ),
            "customer_query": customer_q.strip(),
            "account_query": account_q.strip(),
            "csrf_token": request.state.web_session.csrf_token,
            "active_database_tab": "needs_customer_assignment",
            "errors": {},
        }
    )
    return templates.TemplateResponse(
        request=request,
        name="pages/database_group_assignment.html",
        context=shell,
    )


@router.post(
    "/database/needs-customer-assignment/group/{group_key:path}", response_class=HTMLResponse
)
def needs_customer_assignment_group_resolve(
    group_key: str,
    request: Request,
    customer_id: str = Form(""),
    account_id: str = Form(""),
    customer_q: str = Form(""),
    account_q: str = Form(""),
    new_customer_first_name: str = Form(""),
    new_customer_last_name: str = Form(""),
    create_separate_account: str = Form(""),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    tenant_id = context.tenant_id
    if tenant_id is None or int(tenant_id) < 1:
        raise ApplicationValidationError(
            "Assignment requires trusted tenant context.",
            field_errors=(FieldError("tenant", "Trusted tenant context is required."),),
        )
    selected_customer_id, customer_error = _parse_optional_id(customer_id, field="customer")
    selected_account_id, account_error = _parse_optional_id(account_id, field="account")
    first_name = new_customer_first_name.strip()
    last_name = new_customer_last_name.strip()
    creating_person = bool(first_name or last_name)
    create_separate = create_separate_account.strip().lower() in {"1", "true", "on", "yes"}
    errors: dict[str, str] = {}
    if customer_error:
        errors["customer_id"] = customer_error
    if account_error:
        errors["account_id"] = account_error
    if creating_person and selected_customer_id is not None:
        errors["customer_id"] = "Choose either an existing customer or create a new person."
    if create_separate and selected_account_id is not None:
        errors["account_id"] = "Choose either an existing account or create a separate account."
    if creating_person and (not first_name or not last_name):
        errors["new_customer_first_name"] = "First name and last name are required."
    if (
        not creating_person
        and selected_customer_id is None
        and selected_account_id is None
        and not create_separate
    ):
        errors["form"] = (
            "Select a servicing customer, create a new person, or link a commercial account."
        )
    if errors:
        return RedirectResponse(
            f"/database/needs-customer-assignment/group/{group_key}?customer_q={customer_q}&account_q={account_q}",
            status_code=303,
        )

    with request.app.state.runtime.unit_of_work() as uow:
        portfolio = request.app.state.runtime.portfolio(uow.session, actor=context.actor)
        groups = portfolio.list_needs_customer_assignment_grouped()
        target = None
        for g in groups:
            if g.group_key == group_key:
                target = g
                break
        if target is None:
            raise ResourceNotFoundError(
                "This assignment group no longer exists.",
                error_code="assignment_group.not_found",
            )

        identity_svc = request.app.state.runtime.identity(uow.session, actor=context.actor)
        # All or nothing: a policy that cannot take the assignment raises, and the
        # enclosing savepoint undoes the whole group, including policies already
        # done. The savepoint also keeps SQLite from committing the first policy's
        # own savepoint when it is released outside an explicit transaction.
        with uow.session.begin_nested():
            for index, summary in enumerate(target.policies):
                lead = index == 0
                policy = uow.session.get(PolicyModel, summary.id)
                if policy is None or policy.customer_id is not None:
                    raise StaleVersionError(
                        "This group changed after you opened it. Reload and try again."
                    )
                try:
                    # The first policy runs any create action once, through the audited
                    # assignment path; the rest of the group reuses the resulting ids.
                    decision = identity_svc.resolve_customer_assignment(
                        policy_id=int(policy.id),
                        customer_id=selected_customer_id,
                        account_id=selected_account_id,
                        expected_version=int(policy.version),
                        idempotency_key=f"bulk-{context.correlation_id or 'none'}-{policy.id}",
                        tenant_id=int(tenant_id),
                        correlation_id=context.correlation_id,
                        create_first_name=first_name if lead else "",
                        create_last_name=last_name if lead else "",
                        create_separate_account=create_separate and lead,
                    )
                except ValueError as exc:
                    message = (
                        f"Policy {summary.policy_number or policy.id}: {exc} Nothing was assigned."
                    )
                    raise ApplicationValidationError(
                        message,
                        field_errors=(FieldError("form", message),),
                    ) from exc
                if lead:
                    selected_customer_id = decision.customer_id
                    if create_separate:
                        selected_account_id = decision.account_id
        uow.commit()

    return RedirectResponse(
        "/database/needs-customer-assignment?assigned=1",
        status_code=303,
    )


# "v" marks a preference stored since "relevance" became the default sort.
_POLICY_VIEW_VERSION = "2"
_POLICY_VIEW_PREFERENCES = {
    "sort": POLICY_SORTS,
    "group": frozenset({"0", "1"}),
    "v": frozenset({_POLICY_VIEW_VERSION}),
}


def _remember_policy_view(request: Request, response, view) -> Response:
    remember_view_preferences(
        response,
        POLICY_VIEW_COOKIE,
        {
            "sort": view.sort,
            "group": "1" if view.grouped else "0",
            "v": _POLICY_VIEW_VERSION,
        },
        request.app.state.web_settings,
    )
    return response


@router.get("/database/policies", response_class=HTMLResponse)
def policy_list(
    request: Request,
    query: str = "",
    q: str = "",
    policy_type: str = "",
    status: str = "",
    sort: str = POLICY_DEFAULT_SORT,
    page: int = 1,
    group: str = "1",
    deleted: str = "",
    cleanup: str = "",
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
):
    if not has_explicit_view_params(request, _POLICY_LIST_PARAMS):
        stored = read_view_preferences(request, POLICY_VIEW_COOKIE, _POLICY_VIEW_PREFERENCES)
        sort = stored.get("sort", sort)
        # Before "relevance" was the default, every visit stored updated_desc, which
        # then also meant best match while searching; read such an unversioned
        # preference as the default. A versioned updated_desc was chosen.
        if sort == "updated_desc" and "v" not in stored:
            sort = POLICY_DEFAULT_SORT
        group = stored.get("group", group)
    try:
        search = PolicySearchQuery(
            query=query or q,
            filters=PolicyFilters(policy_type=policy_type.strip()),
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
        counts = portfolio.count_policy_segments(search.query, filters=search.filters)
    view = present_policy_ledger(
        result,
        search,
        counts,
        grouped=group != "0",
        bitrix_portal_url=bitrix_portal_url(request.app.state.runtime.settings),
    )
    params = [
        (key, value)
        for key, value in request.query_params.multi_items()
        if key in _POLICY_LIST_PARAMS
    ]
    results_url = request.url.path + (f"?{urlencode(params)}" if params else "")
    list_notice = None
    if deleted:
        cleanup_messages = {
            "removed": " The orphaned extraction-only customer profile was also removed.",
            "retained": " The linked customer profile was retained.",
            "none": "",
        }
        list_notice = f"Policy {deleted} was deleted.{cleanup_messages.get(cleanup, '')}"
    page_context = {
        "ledger": view,
        "results_url": results_url,
        "list_notice": list_notice,
        "active_database_tab": "policies",
        "database_tab_target": True,
        "csrf_token": request.state.web_session.csrf_token,
    }
    if wants_partial_page(request) and hx_target_id(request) == "database-page-content":
        response = templates.TemplateResponse(
            request=request,
            name="fragments/database_tab_response.html",
            context={
                **page_context,
                "database_content_template": "fragments/database_policies_content.html",
                "database_tab_oob": True,
            },
            headers={"Vary": HTMX_VARY_HEADERS},
        )
        return _remember_policy_view(request, response, view)
    if wants_partial_page(request):
        response = templates.TemplateResponse(
            request=request,
            name="fragments/policy_ledger_response.html",
            context=page_context,
            headers={"Vary": HTMX_VARY_HEADERS},
        )
        return _remember_policy_view(request, response, view)

    shell = build_shell_context(request, context)
    shell.update({"page_title": "Database", **page_context})
    response = templates.TemplateResponse(
        request=request,
        name="pages/database_policies.html",
        context=shell,
        headers={"Vary": HTMX_VARY_HEADERS},
    )
    return _remember_policy_view(request, response, view)


@router.post("/database/policies/export")
def export_selected_policies(
    request: Request,
    policy_id: list[int] = Form(default=[]),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
):
    require_capability(context, Capability.DATABASE_EXPORT)
    try:
        with request.app.state.runtime.unit_of_work() as uow:
            report_file = request.app.state.runtime.database_reports(
                uow.session, actor=context.actor
            ).build_selected_policies_file(tuple(policy_id))
    except ValueError as exc:
        raise ApplicationValidationError(
            "The policy export selection is invalid.",
            field_errors=(FieldError("policy_id", str(exc)),),
        ) from exc
    byte_limit = request.app.state.web_settings.report_sync_byte_limit
    if len(report_file.content) > byte_limit:
        raise PayloadTooLargeError(
            "The selected policies exceed the synchronous payload limit.",
            field_errors=(
                FieldError(
                    "policy_id",
                    f"Generated payload exceeds {byte_limit} bytes.",
                    code="too_large",
                ),
            ),
        )
    with request.app.state.runtime.unit_of_work() as uow:
        request.app.state.runtime.portfolio(
            uow.session, actor=context.actor
        ).record_database_export(
            scope=report_file.scope,
            report_format="excel",
            policy_count=report_file.policy_count,
            commit=False,
        )
        uow.commit()
    return Response(
        content=report_file.content,
        media_type=report_file.media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{report_file.filename}"',
            "Cache-Control": "private, no-store",
            "Content-Length": str(len(report_file.content)),
        },
    )


@router.get("/database/policies/{policy_id}/preview", response_class=HTMLResponse)
def policy_preview(
    policy_id: int,
    request: Request,
    back: str = "/database/policies",
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
):
    detail = _load_policy_detail(request, policy_id)
    back_href = _safe_policy_detail_back_href(back)
    return templates.TemplateResponse(
        request=request,
        name="fragments/policy_ledger_preview.html",
        context={
            "preview": present_policy_preview(
                detail,
                bitrix_portal_url=bitrix_portal_url(request.app.state.runtime.settings),
                assign_back_href=(
                    back_href if urlsplit(back_href).path == ASSIGNMENT_QUEUE_PATH else ""
                ),
            ),
            "back_href": back_href,
        },
        headers={"Vary": HTMX_VARY_HEADERS},
    )


_CANCELLATION_NOTICES = {
    "canceled": "Policy canceled.",
    "reinstated": "Policy reinstated.",
}


def load_policy_cancellation_view(
    request: Request,
    context: RequestContext,
    session,
    detail,
    **form,
):
    """Cancellation card for a policy: current state, history, and forms."""
    tenant_id = context.tenant_id if context.tenant_id is not None else 1
    history = PolicyCancellationService(session).history(
        policy_id=detail.id, tenant_id=int(tenant_id)
    )
    return present_policy_cancellation(
        policy_id=detail.id,
        version=detail.version,
        status=detail.status,
        history=history,
        can_write=context.has_capability(Capability.POLICY_WRITE),
        idempotency_key=form.pop("idempotency_key", None) or str(uuid4()),
        **form,
    )


def render_policy_detail_page(
    request: Request,
    context: RequestContext,
    policy_id: int,
    *,
    back: str = "/database/policies",
    notice: str | None = None,
    status_code: int = 200,
    cancellation_form: dict | None = None,
    page_title: str | None = None,
    extra: dict | None = None,
    coi_page: int = 1,
):
    """Full policy page; ``extra`` opens one section's editor or the delete review."""
    with request.app.state.runtime.unit_of_work() as uow:
        portfolio = request.app.state.runtime.portfolio(uow.session)
        detail = portfolio.get_policy_detail_dto(policy_id)
        if detail is None:
            raise ResourceNotFoundError(
                "The requested policy no longer exists.",
                error_code="policy.not_found",
            )
        page_size = 20
        certificates, count, _ = portfolio.query.certificate_history(
            (policy_id,),
            tenant_id=int(context.tenant_id or 1),
            limit=page_size,
            offset=(coi_page - 1) * page_size,
        )
        cancellation = load_policy_cancellation_view(
            request, context, uow.session, detail, **(cancellation_form or {})
        )
    back_href = _safe_policy_detail_back_href(back)
    shell = build_shell_context(request, context)
    shell.update(
        {
            "page_title": page_title or detail.policy_number,
            "detail": _present_detail(request, context, detail, back_href=back_href),
            "certificates": present_certificates(certificates),
            "certificate_count": count,
            "coi_page": coi_page,
            "more_certificates": coi_page * page_size < count,
            "page_notice": notice,
            "cancellation": cancellation,
            "csrf_token": request.state.web_session.csrf_token,
            "delete_view": (
                present_policy_delete_link(policy_id)
                if context.has_capability(Capability.POLICY_DELETE)
                else None
            ),
            **(extra or {}),
        }
    )
    return templates.TemplateResponse(
        request=request,
        name="pages/policy_detail.html",
        context=shell,
        status_code=status_code,
        headers={"Vary": HTMX_VARY_HEADERS},
    )


def _present_detail(request: Request, context: RequestContext, detail, **kwargs):
    return present_policy_detail(
        detail,
        bitrix_portal_url=bitrix_portal_url(request.app.state.runtime.settings),
        can_edit=context.has_capability(Capability.POLICY_WRITE),
        can_compose_no_loss=context.has_capability(Capability.NO_LOSS_COMPOSE),
        can_compose_cancellation=context.has_capability(Capability.CANCELLATION_COMPOSE),
        **kwargs,
    )


# A save that changed nothing reads as neutral, not as a success.
_SAVE_NOTICE_TONES = {"No changes detected.": "neutral"}


def _render_policy_section_read(
    request: Request, context: RequestContext, detail, section: str, **fragment
):
    """One policy section's read view, e.g. after a save or a cancelled edit."""
    notices = [value for key, value in fragment.items() if key.endswith("_notice")]
    return templates.TemplateResponse(
        request=request,
        name=f"fragments/policy_{section}_read.html",
        context={
            "detail": _present_detail(request, context, detail),
            "notice_tone": _SAVE_NOTICE_TONES.get(notices[0] if notices else "", "success"),
            **fragment,
        },
        headers={"Vary": HTMX_VARY_HEADERS},
    )


@router.get("/database/policies/{policy_id}", response_class=HTMLResponse)
def policy_detail(
    policy_id: int,
    request: Request,
    back: str = "/database/policies",
    saved: int = 0,
    coi_page: int = 1,
    cancellation: str = "",
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
):
    notice = "Policy details updated." if saved else _CANCELLATION_NOTICES.get(cancellation)
    return render_policy_detail_page(
        request, context, policy_id, back=back, notice=notice, coi_page=max(1, coi_page)
    )


@router.get("/database/policies/{policy_id}/history", response_class=HTMLResponse)
def policy_history(
    policy_id: int,
    request: Request,
    page: int = 1,
    entry: str | None = None,
    back: str = "",
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
):
    try:
        with request.app.state.runtime.unit_of_work() as uow:
            portfolio = request.app.state.runtime.portfolio(uow.session)
            detail = portfolio.get_policy_detail_dto(policy_id)
            result = portfolio.list_policy_history(
                policy_id,
                page=page,
                page_size=10,
            )
    except ValueError as exc:
        raise ApplicationValidationError(
            "The history page is invalid.",
            field_errors=(FieldError("page", str(exc)),),
        ) from exc
    if detail is None or result is None:
        raise ResourceNotFoundError(
            "The requested policy no longer exists.",
            error_code="policy.not_found",
        )
    selected_entry_key = None
    if entry and entry.startswith(("legacy:", "revision:")):
        selected_entry_key = entry
    history_view = present_policy_history(
        result,
        policy_id=policy_id,
        selected_entry_key=selected_entry_key,
        back_href=_safe_policy_detail_back_href(back),
    )
    if wants_fragment_response(request):
        if hx_target_id(request) == "policy-history-detail":
            return templates.TemplateResponse(
                request=request,
                name="fragments/policy_history_detail.html",
                context={
                    "entry": history_view.selected_entry,
                    "history": history_view,
                    "timeline_oob": True,
                },
                headers={"Vary": HTMX_VARY_HEADERS},
            )
        return templates.TemplateResponse(
            request=request,
            name="fragments/policy_history.html",
            context={"history": history_view},
            headers={"Vary": HTMX_VARY_HEADERS},
        )
    shell = build_shell_context(request, context)
    shell.update(
        {
            "page_title": f"History · {detail.policy_number}",
            "detail": present_policy_detail(detail),
            "history": history_view,
        }
    )
    return templates.TemplateResponse(
        request=request,
        name="pages/policy_history.html",
        context=shell,
        headers={"Vary": HTMX_VARY_HEADERS},
    )


def _render_vehicle_editor(
    request: Request,
    context: RequestContext,
    detail,
    *,
    rows: list[dict[str, str]] | None = None,
    errors: dict[int, dict[str, str]] | None = None,
    message: str | None = None,
    collection_error: str | None = None,
    status_code: int = 200,
):
    editor = present_vehicle_editor(
        detail,
        rows=rows,
        errors=errors,
        message=message,
        collection_error=collection_error,
    )
    fragment = {"vehicle_editor": editor, "csrf_token": request.state.web_session.csrf_token}
    if wants_fragment_response(request):
        return templates.TemplateResponse(
            request=request,
            name="fragments/policy_vehicles_editor.html",
            context=fragment,
            status_code=status_code,
            headers={"Vary": HTMX_VARY_HEADERS},
        )
    return render_policy_detail_page(
        request,
        context,
        detail.id,
        status_code=status_code,
        page_title=f"Edit vehicles · {detail.policy_number}",
        extra={"vehicle_editor": editor, "vehicle_edit_mode": True},
    )


@router.post("/database/policies/{policy_id}/vehicles", response_class=HTMLResponse)
async def policy_vehicles_update(
    policy_id: int,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    form = await request.form()
    detail = _load_policy_detail(request, policy_id)
    parsed = parse_vehicle_rows(form_items(form))
    drafts, vehicles, errors, collection_error = (
        parsed.drafts,
        parsed.normalized,
        parsed.errors,
        parsed.collection_error,
    )
    if str(form.get("vehicles_present") or "") != "1":
        collection_error = "The vehicle collection marker is missing."
    try:
        expected_version = int(str(form.get("version") or ""))
        if expected_version < 1:
            raise ValueError
    except ValueError:
        expected_version = 0
        collection_error = "The policy version is invalid. Reload and try again."
    if errors or collection_error:
        return _render_vehicle_editor(
            request,
            context,
            detail,
            rows=drafts,
            errors=errors,
            collection_error=collection_error,
            message="Correct the vehicle fields before saving.",
            status_code=422,
        )
    try:
        with request.app.state.runtime.unit_of_work() as uow:
            policy = request.app.state.runtime.portfolio(uow.session).get_policy(policy_id)
            if policy is None:
                raise ResourceNotFoundError(
                    "The requested policy no longer exists.", error_code="policy.not_found"
                )
            success, message = request.app.state.runtime.policy_persistence(
                uow.session,
                actor=context.actor,
            ).update_vehicle_collection(
                policy,
                vehicles,
                expected_version=expected_version,
                commit=False,
            )
            if not success:
                raise ApplicationValidationError(message)
            uow.commit()
    except StaleVersionError:
        current = _load_policy_detail(request, policy_id)
        return _render_vehicle_editor(
            request,
            context,
            current,
            rows=drafts,
            collection_error="This policy changed after you opened the vehicle editor.",
            message="Your vehicle draft was preserved. Review and submit it again.",
            status_code=409,
        )
    if wants_fragment_response(request):
        refreshed = _load_policy_detail(request, policy_id)
        return _render_policy_section_read(
            request, context, refreshed, "vehicles", vehicle_notice=message
        )
    return RedirectResponse(f"/database/policies/{policy_id}?saved=1", status_code=303)


def _render_driver_editor(
    request: Request,
    context: RequestContext,
    detail,
    *,
    rows: list[dict[str, str]] | None = None,
    errors: dict[int, dict[str, str]] | None = None,
    message: str | None = None,
    collection_error: str | None = None,
    status_code: int = 200,
):
    editor = present_driver_editor(
        detail,
        rows=rows,
        errors=errors,
        message=message,
        collection_error=collection_error,
    )
    fragment = {"driver_editor": editor, "csrf_token": request.state.web_session.csrf_token}
    if wants_fragment_response(request):
        return templates.TemplateResponse(
            request=request,
            name="fragments/policy_drivers_editor.html",
            context=fragment,
            status_code=status_code,
            headers={"Vary": HTMX_VARY_HEADERS},
        )
    return render_policy_detail_page(
        request,
        context,
        detail.id,
        status_code=status_code,
        page_title=f"Edit drivers · {detail.policy_number}",
        extra={"driver_editor": editor, "driver_edit_mode": True},
    )


@router.post("/database/policies/{policy_id}/drivers", response_class=HTMLResponse)
async def policy_drivers_update(
    policy_id: int,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    form = await request.form()
    detail = _load_policy_detail(request, policy_id)
    parsed = parse_driver_rows(form_items(form))
    drafts, drivers, errors, collection_error = (
        parsed.drafts,
        parsed.normalized,
        parsed.errors,
        parsed.collection_error,
    )
    if str(form.get("drivers_present") or "") != "1":
        collection_error = "The driver collection marker is missing."
    try:
        expected_version = int(str(form.get("version") or ""))
        if expected_version < 1:
            raise ValueError
    except ValueError:
        expected_version = 0
        collection_error = "The policy version is invalid. Reload and try again."
    if errors or collection_error:
        return _render_driver_editor(
            request,
            context,
            detail,
            rows=drafts,
            errors=errors,
            collection_error=collection_error,
            message="Correct the driver fields before saving.",
            status_code=422,
        )
    try:
        with request.app.state.runtime.unit_of_work() as uow:
            policy = request.app.state.runtime.portfolio(uow.session).get_policy(policy_id)
            if policy is None:
                raise ResourceNotFoundError(
                    "The requested policy no longer exists.", error_code="policy.not_found"
                )
            success, message = request.app.state.runtime.policy_persistence(
                uow.session, actor=context.actor
            ).update_driver_collection(
                policy, drivers, expected_version=expected_version, commit=False
            )
            if not success:
                raise ApplicationValidationError(message)
            uow.commit()
    except StaleVersionError:
        current = _load_policy_detail(request, policy_id)
        return _render_driver_editor(
            request,
            context,
            current,
            rows=drafts,
            collection_error="This policy changed after you opened the driver editor.",
            message="Your driver draft was preserved. Review and submit it again.",
            status_code=409,
        )
    if wants_fragment_response(request):
        refreshed = _load_policy_detail(request, policy_id)
        return _render_policy_section_read(
            request, context, refreshed, "drivers", driver_notice=message
        )
    return RedirectResponse(f"/database/policies/{policy_id}?saved=1", status_code=303)


def _render_coverage_editor(
    request: Request,
    context: RequestContext,
    detail,
    *,
    rows=None,
    errors=None,
    message=None,
    collection_error=None,
    status_code: int = 200,
):
    editor = present_coverage_editor(
        detail, rows=rows, errors=errors, message=message, collection_error=collection_error
    )
    fragment = {"coverage_editor": editor, "csrf_token": request.state.web_session.csrf_token}
    if wants_fragment_response(request):
        return templates.TemplateResponse(
            request=request,
            name="fragments/policy_coverages_editor.html",
            context=fragment,
            status_code=status_code,
            headers={"Vary": HTMX_VARY_HEADERS},
        )
    return render_policy_detail_page(
        request,
        context,
        detail.id,
        status_code=status_code,
        page_title=f"Edit coverages · {detail.policy_number}",
        extra={"coverage_editor": editor, "coverage_edit_mode": True},
    )


@router.post("/database/policies/{policy_id}/coverages", response_class=HTMLResponse)
async def policy_coverages_update(
    policy_id: int,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    form = await request.form()
    detail = _load_policy_detail(request, policy_id)
    blocker = coverage_edit_blocker(
        coverages=detail.coverages,
        vehicle_vins=(vehicle.vin for vehicle in detail.vehicles),
    )
    parsed = parse_coverage_rows(
        form_items(form),
        eligible_vins=eligible_coverage_vins(vehicle.vin for vehicle in detail.vehicles),
    )
    drafts, coverages, errors, collection_error = (
        parsed.drafts,
        parsed.normalized,
        parsed.errors,
        parsed.collection_error,
    )
    collection_error = blocker or collection_error
    if str(form.get("coverages_present") or "") != "1":
        collection_error = "The coverage collection marker is missing."
    try:
        expected_version = int(str(form.get("version") or ""))
        if expected_version < 1:
            raise ValueError
    except ValueError:
        expected_version = 0
        collection_error = "The policy version is invalid. Reload and try again."
    if errors or collection_error:
        return _render_coverage_editor(
            request,
            context,
            detail,
            rows=drafts,
            errors=errors,
            collection_error=collection_error,
            message="Correct the coverage fields before saving.",
            status_code=422,
        )
    try:
        with request.app.state.runtime.unit_of_work() as uow:
            policy = request.app.state.runtime.portfolio(uow.session).get_policy(policy_id)
            if policy is None:
                raise ResourceNotFoundError(
                    "The requested policy no longer exists.", error_code="policy.not_found"
                )
            success, message = request.app.state.runtime.policy_persistence(
                uow.session, actor=context.actor
            ).update_coverage_collection(
                policy, coverages, expected_version=expected_version, commit=False
            )
            if not success:
                raise ApplicationValidationError(message)
            uow.commit()
    except StaleVersionError:
        current = _load_policy_detail(request, policy_id)
        return _render_coverage_editor(
            request,
            context,
            current,
            rows=drafts,
            collection_error="This policy changed after you opened the coverage editor.",
            message="Your coverage draft was preserved. Review and submit it again.",
            status_code=409,
        )
    if wants_fragment_response(request):
        refreshed = _load_policy_detail(request, policy_id)
        return _render_policy_section_read(
            request, context, refreshed, "coverages", coverage_notice=message
        )
    return RedirectResponse(f"/database/policies/{policy_id}?saved=1", status_code=303)


def _render_interest_editor(
    request: Request,
    context: RequestContext,
    detail,
    *,
    rows=None,
    errors=None,
    message=None,
    collection_error=None,
    status_code: int = 200,
):
    editor = present_interest_editor(
        detail, rows=rows, errors=errors, message=message, collection_error=collection_error
    )
    fragment = {"interest_editor": editor, "csrf_token": request.state.web_session.csrf_token}
    if wants_fragment_response(request):
        return templates.TemplateResponse(
            request=request,
            name="fragments/policy_interests_editor.html",
            context=fragment,
            status_code=status_code,
            headers={"Vary": HTMX_VARY_HEADERS},
        )
    return render_policy_detail_page(
        request,
        context,
        detail.id,
        status_code=status_code,
        page_title=f"Edit interests · {detail.policy_number}",
        extra={"interest_editor": editor, "interest_edit_mode": True},
    )


@router.post("/database/policies/{policy_id}/interests", response_class=HTMLResponse)
async def policy_interests_update(
    policy_id: int,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    form = await request.form()
    detail = _load_policy_detail(request, policy_id)
    drafts, interests, errors, collection_error = (
        (parsed := parse_interest_rows(form_items(form))).drafts,
        parsed.normalized,
        parsed.errors,
        parsed.collection_error,
    )
    if str(form.get("interests_present") or "") != "1":
        collection_error = "The additional-interest collection marker is missing."
    try:
        expected_version = int(str(form.get("version") or ""))
        if expected_version < 1:
            raise ValueError
    except ValueError:
        expected_version = 0
        collection_error = "The policy version is invalid. Reload and try again."
    if errors or collection_error:
        return _render_interest_editor(
            request,
            context,
            detail,
            rows=drafts,
            errors=errors,
            collection_error=collection_error,
            message="Correct the additional-interest fields before saving.",
            status_code=422,
        )
    try:
        with request.app.state.runtime.unit_of_work() as uow:
            policy = request.app.state.runtime.portfolio(uow.session).get_policy(policy_id)
            if policy is None:
                raise ResourceNotFoundError(
                    "The requested policy no longer exists.", error_code="policy.not_found"
                )
            success, message = request.app.state.runtime.policy_persistence(
                uow.session, actor=context.actor
            ).update_additional_interest_collection(
                policy, interests, expected_version=expected_version, commit=False
            )
            if not success:
                raise ApplicationValidationError(message)
            uow.commit()
    except StaleVersionError:
        current = _load_policy_detail(request, policy_id)
        return _render_interest_editor(
            request,
            context,
            current,
            rows=drafts,
            collection_error="This policy changed after you opened the additional-interest editor.",
            message="Your additional-interest draft was preserved. Review and submit it again.",
            status_code=409,
        )
    if wants_fragment_response(request):
        refreshed = _load_policy_detail(request, policy_id)
        return _render_policy_section_read(
            request, context, refreshed, "interests", interest_notice=message
        )
    return RedirectResponse(f"/database/policies/{policy_id}?saved=1", status_code=303)


def _render_policy_delete_confirmation(
    request: Request,
    context: RequestContext,
    impact,
    *,
    message: str | None = None,
    confirmation: str = "",
    status_code: int = 200,
):
    view = present_policy_delete(impact, message=message, confirmation=confirmation)
    if wants_fragment_response(request):
        return templates.TemplateResponse(
            request=request,
            name="fragments/policy_delete_confirmation.html",
            context={"delete_view": view, "csrf_token": request.state.web_session.csrf_token},
            status_code=status_code,
            headers={"Vary": HTMX_VARY_HEADERS},
        )
    return render_policy_detail_page(
        request,
        context,
        impact.policy_id,
        status_code=status_code,
        page_title=f"Delete {impact.policy_number}",
        extra={"delete_view": view, "delete_confirm_mode": True},
    )


@router.get("/database/policies/{policy_id}/delete", response_class=HTMLResponse)
def policy_delete_confirmation(
    policy_id: int,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_DELETE)),
):
    with request.app.state.runtime.unit_of_work() as uow:
        impact = request.app.state.runtime.portfolio(uow.session).get_policy_deletion_impact(
            policy_id
        )
    if impact is None:
        raise ResourceNotFoundError(
            "The requested policy no longer exists.", error_code="policy.not_found"
        )
    return _render_policy_delete_confirmation(request, context, impact)


@router.post("/database/policies/{policy_id}/delete", response_class=HTMLResponse)
def policy_delete(
    policy_id: int,
    request: Request,
    version: str = Form(...),
    confirmation: str = Form(""),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_DELETE)),
):
    with request.app.state.runtime.unit_of_work() as uow:
        impact = request.app.state.runtime.portfolio(uow.session).get_policy_deletion_impact(
            policy_id
        )
    if impact is None:
        raise ResourceNotFoundError(
            "The requested policy no longer exists.", error_code="policy.not_found"
        )
    try:
        expected_version = int(version)
        if expected_version < 1:
            raise ValueError
    except ValueError:
        expected_version = 0
    message = None
    status_code = 422
    if expected_version < 1:
        message = "The policy version is invalid. Reload and try again."
    elif confirmation.strip() != impact.policy_number:
        message = "Type the policy number exactly as shown."
    elif impact.inbound_replacements:
        message = "Deletion is blocked by an inbound replacement-policy reference."
        status_code = 409
    if message:
        return _render_policy_delete_confirmation(
            request,
            context,
            impact,
            message=message,
            confirmation=confirmation,
            status_code=status_code,
        )
    try:
        with request.app.state.runtime.unit_of_work() as uow:
            result = request.app.state.runtime.portfolio(
                uow.session, actor=context.actor
            ).delete_policy_by_id(
                policy_id,
                expected_version=expected_version,
                commit=False,
            )
            if result is None:
                raise ResourceNotFoundError(
                    "The requested policy no longer exists.",
                    error_code="policy.not_found",
                )
            uow.commit()
    except StaleVersionError:
        with request.app.state.runtime.unit_of_work() as uow:
            current = request.app.state.runtime.portfolio(uow.session).get_policy_deletion_impact(
                policy_id
            )
        if current is None:
            raise ResourceNotFoundError(
                "The requested policy no longer exists.",
                error_code="policy.not_found",
            )
        return _render_policy_delete_confirmation(
            request,
            context,
            current,
            message="This policy changed after deletion was opened. Review the current impact and confirm again.",
            confirmation=confirmation,
            status_code=409,
        )
    except Exception as exc:
        with request.app.state.runtime.unit_of_work() as uow:
            request.app.state.runtime.portfolio(
                uow.session, actor=context.actor
            ).record_policy_delete_failure(
                type(exc).__name__,
                commit=False,
            )
            uow.commit()
        raise
    cleanup_result = result.get("customer_cleanup", {})
    if cleanup_result.get("deleted"):
        cleanup = "removed"
    elif cleanup_result.get("reason") in {"has_policies", "manual_or_contact_data"}:
        cleanup = "retained"
    else:
        cleanup = "none"
    redirect = "/database/policies?" + urlencode(
        {"deleted": result["deleted_policy_number"], "cleanup": cleanup}
    )
    if wants_fragment_response(request):
        return Response(status_code=204, headers={"HX-Redirect": redirect})
    return RedirectResponse(redirect, status_code=303)


def _policy_form_values(**values: str) -> tuple[dict[str, str | None], dict[str, str]]:
    cleaned = {key: str(value or "").strip() for key, value in values.items()}
    errors: dict[str, str] = {}
    if not cleaned["insured_name"]:
        errors["insured_name"] = "Insured name is required."
    length_limits = {
        "insured_name": 255,
        "business_name": 255,
        "carrier_name": 255,
        "underwriter_name": 255,
        "naic_number": 32,
        "premium": 80,
        "financial_responsibility_name": 255,
        "insured_address": 255,
        "insured_city": 120,
        "insured_zip": 20,
    }
    for field, limit in length_limits.items():
        if len(cleaned[field]) > limit:
            errors[field] = f"Must be {limit} characters or fewer."
    state = cleaned["insured_state_code"].upper()
    cleaned["insured_state_code"] = state
    if state and (len(state) != 2 or not state.isalpha()):
        errors["insured_state_code"] = "Use a two-letter state code."
    parsed_dates: dict[str, date | None] = {}
    for field in ("effective_date", "expiration_date"):
        try:
            parsed_dates[field] = date.fromisoformat(cleaned[field]) if cleaned[field] else None
        except ValueError:
            errors[field] = "Use a valid date."
            parsed_dates[field] = None
    if (
        parsed_dates["effective_date"]
        and parsed_dates["expiration_date"]
        and parsed_dates["expiration_date"] < parsed_dates["effective_date"]
    ):
        errors["expiration_date"] = "Expiration must not be before the effective date."
    if any(ord(character) < 32 for character in cleaned["premium"]):
        errors["premium"] = "Premium contains unsupported characters."
    payload: dict[str, str | None] = {key: (value or None) for key, value in cleaned.items()}
    return payload, errors


def _load_policy_detail(request: Request, policy_id: int):
    with request.app.state.runtime.unit_of_work() as uow:
        detail = request.app.state.runtime.portfolio(uow.session).get_policy_detail_dto(policy_id)
    if detail is None:
        raise ResourceNotFoundError(
            "The requested policy no longer exists.",
            error_code="policy.not_found",
        )
    return detail


def _render_policy_editor(
    request: Request,
    context: RequestContext,
    detail,
    *,
    values: dict[str, str] | None = None,
    errors: dict[str, str] | None = None,
    message: str | None = None,
    status_code: int = 200,
):
    editor = present_policy_editor(detail, values=values, errors=errors, message=message)
    fragment_context = {"editor": editor, "csrf_token": request.state.web_session.csrf_token}
    if wants_fragment_response(request):
        return templates.TemplateResponse(
            request=request,
            name="fragments/policy_details_editor.html",
            context=fragment_context,
            status_code=status_code,
            headers={"Vary": HTMX_VARY_HEADERS},
        )
    return render_policy_detail_page(
        request,
        context,
        detail.id,
        status_code=status_code,
        page_title=f"Edit {detail.policy_number}",
        extra={"editor": editor, "edit_mode": True},
    )


@router.post("/database/policies/{policy_id}", response_class=HTMLResponse)
def policy_update(
    policy_id: int,
    request: Request,
    version: str = Form(...),
    insured_name: str = Form(""),
    business_name: str = Form(""),
    carrier_name: str = Form(""),
    underwriter_name: str = Form(""),
    naic_number: str = Form(""),
    effective_date: str = Form(""),
    expiration_date: str = Form(""),
    premium: str = Form(""),
    financial_responsibility_name: str = Form(""),
    insured_address: str = Form(""),
    insured_city: str = Form(""),
    insured_state_code: str = Form(""),
    insured_zip: str = Form(""),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    submitted = {
        "insured_name": insured_name,
        "business_name": business_name,
        "carrier_name": carrier_name,
        "underwriter_name": underwriter_name,
        "naic_number": naic_number,
        "effective_date": effective_date,
        "expiration_date": expiration_date,
        "premium": premium,
        "financial_responsibility_name": financial_responsibility_name,
        "insured_address": insured_address,
        "insured_city": insured_city,
        "insured_state_code": insured_state_code,
        "insured_zip": insured_zip,
    }
    payload, errors = _policy_form_values(**submitted)
    try:
        expected_version = int(version)
        if expected_version < 1:
            raise ValueError
    except ValueError:
        errors["version"] = "The policy version is invalid. Reload and try again."
        expected_version = 0
    detail = _load_policy_detail(request, policy_id)
    if errors:
        return _render_policy_editor(
            request,
            context,
            detail,
            values={key: str(value or "") for key, value in payload.items()},
            errors=errors,
            message="Correct the highlighted fields.",
            status_code=422,
        )
    try:
        with request.app.state.runtime.unit_of_work() as uow:
            portfolio = request.app.state.runtime.portfolio(uow.session)
            policy = portfolio.get_policy(policy_id)
            if policy is None:
                raise ResourceNotFoundError(
                    "The requested policy no longer exists.",
                    error_code="policy.not_found",
                )
            success, message = request.app.state.runtime.policy_persistence(
                uow.session,
                actor=context.actor,
            ).update_policy(
                policy,
                payload,
                expected_version=expected_version,
                commit=False,
            )
            if not success:
                raise ApplicationValidationError(message)
            uow.commit()
    except StaleVersionError:
        current = _load_policy_detail(request, policy_id)
        return _render_policy_editor(
            request,
            context,
            current,
            values={key: str(value or "") for key, value in payload.items()},
            errors={"version": "This policy changed after you opened it."},
            message="Review the current policy and submit your changes again.",
            status_code=409,
        )
    if wants_fragment_response(request):
        refreshed = _load_policy_detail(request, policy_id)
        return templates.TemplateResponse(
            request=request,
            name="fragments/policy_details_read.html",
            context={
                "detail": _present_detail(
                    request,
                    context,
                    refreshed,
                    notice=message,
                    notice_tone="neutral" if message == "No changes detected." else "success",
                ),
                # The hero repeats saved fields (insured, term, premium, carrier).
                "hero_oob": True,
            },
            headers={"Vary": HTMX_VARY_HEADERS},
        )
    return RedirectResponse(
        f"/database/policies/{policy_id}?saved=1",
        status_code=303,
    )


_POLICY_SECTION_EDITORS = {
    "details": _render_policy_editor,
    "coverages": _render_coverage_editor,
    "vehicles": _render_vehicle_editor,
    "drivers": _render_driver_editor,
    "interests": _render_interest_editor,
}


def _add_policy_section_routes(section: str) -> None:
    """GET a section's read view (Cancel, after a save) or its editor (Edit).

    The editor loads the current version, so an edit always starts from what
    is stored now. Saving still checks that version (409 on a conflict).
    """

    def read_section(
        policy_id: int,
        request: Request,
        context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
    ):
        if not wants_fragment_response(request):
            return RedirectResponse(
                f"/database/policies/{policy_id}#policy-{section}", status_code=303
            )
        detail = _load_policy_detail(request, policy_id)
        return _render_policy_section_read(request, context, detail, section)

    def edit_section(
        policy_id: int,
        request: Request,
        context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
    ):
        detail = _load_policy_detail(request, policy_id)
        return _POLICY_SECTION_EDITORS[section](request, context, detail)

    router.add_api_route(
        f"/database/policies/{{policy_id}}/{section}",
        read_section,
        methods=["GET"],
        response_class=HTMLResponse,
        name=f"policy_{section}_read",
    )
    router.add_api_route(
        f"/database/policies/{{policy_id}}/{section}/edit",
        edit_section,
        methods=["GET"],
        response_class=HTMLResponse,
        name=f"policy_{section}_edit",
    )


for _section in _POLICY_SECTION_EDITORS:
    _add_policy_section_routes(_section)
