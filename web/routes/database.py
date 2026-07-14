"""Read-only, server-paginated policy database workspace."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from core.application.authorization import Capability
from core.application.context import RequestContext
from core.application.dto.policies import PolicySearchQuery
from core.application.errors import (
    ApplicationValidationError,
    FieldError,
    ResourceNotFoundError,
    StaleVersionError,
)
from web.presenters.database import (
    present_policy_detail,
    present_policy_editor,
    present_policy_history,
    present_policy_results,
)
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
    saved: int = 0,
    history_page: int = 1,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
):
    with request.app.state.runtime.unit_of_work() as uow:
        portfolio = request.app.state.runtime.portfolio(uow.session)
        detail = portfolio.get_policy_detail_dto(policy_id)
        history_result = portfolio.list_policy_history(
            policy_id,
            page=history_page,
            page_size=10,
        )
    if detail is None or history_result is None:
        raise ResourceNotFoundError(
            "The requested policy no longer exists.",
            error_code="policy.not_found",
        )
    back_href = back if back.startswith("/database/policies") and not back.startswith("//") else "/database/policies"
    shell = build_shell_context(request, context)
    shell.update(
        {
            "page_title": detail.policy_number,
            "detail": present_policy_detail(
                detail,
                back_href=back_href,
                notice="Policy details updated." if saved else None,
            ),
            "history": present_policy_history(history_result, policy_id=policy_id),
        }
    )
    return templates.TemplateResponse(
        request=request,
        name="pages/policy_detail.html",
        context=shell,
    )


@router.get("/database/policies/{policy_id}/history", response_class=HTMLResponse)
def policy_history(
    policy_id: int,
    request: Request,
    page: int = 1,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
):
    try:
        with request.app.state.runtime.unit_of_work() as uow:
            result = request.app.state.runtime.portfolio(uow.session).list_policy_history(
                policy_id,
                page=page,
                page_size=10,
            )
    except ValueError as exc:
        raise ApplicationValidationError(
            "The history page is invalid.",
            field_errors=(FieldError("page", str(exc)),),
        ) from exc
    if result is None:
        raise ResourceNotFoundError(
            "The requested policy no longer exists.",
            error_code="policy.not_found",
        )
    if request.headers.get("HX-Request", "").lower() != "true":
        return RedirectResponse(
            f"/database/policies/{policy_id}?history_page={page}",
            status_code=303,
        )
    return templates.TemplateResponse(
        request=request,
        name="fragments/policy_history.html",
        context={"history": present_policy_history(result, policy_id=policy_id)},
    )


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
    payload: dict[str, str | None] = {
        key: (value or None)
        for key, value in cleaned.items()
    }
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
    if request.headers.get("HX-Request", "").lower() == "true":
        return templates.TemplateResponse(
            request=request,
            name="fragments/policy_details_editor.html",
            context=fragment_context,
            status_code=status_code,
        )
    shell = build_shell_context(request, context)
    shell.update(
        {
            "page_title": f"Edit {detail.policy_number}",
            "detail": present_policy_detail(detail),
            "editor": editor,
            "edit_mode": True,
        }
    )
    return templates.TemplateResponse(
        request=request,
        name="pages/policy_detail.html",
        context=shell,
        status_code=status_code,
    )


@router.get("/database/policies/{policy_id}/edit", response_class=HTMLResponse)
def policy_edit(
    policy_id: int,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    return _render_policy_editor(request, context, _load_policy_detail(request, policy_id))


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
    if request.headers.get("HX-Request", "").lower() == "true":
        refreshed = _load_policy_detail(request, policy_id)
        return templates.TemplateResponse(
            request=request,
            name="fragments/policy_details_read.html",
            context={
                "detail": present_policy_detail(
                    refreshed,
                    notice=message,
                    notice_tone="neutral" if message == "No changes detected." else "success",
                )
            },
        )
    return RedirectResponse(
        f"/database/policies/{policy_id}?saved=1",
        status_code=303,
    )
