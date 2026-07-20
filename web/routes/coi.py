"""Create COI policy selection, holder library, and PDF/ZIP generation."""

from __future__ import annotations

from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from core.application.authorization import Capability, require_capability
from core.application.coi_composition import (
    COI_GENERATE_BULK_ZIP_JOB_TYPE,
    MAX_BULK_HOLDERS,
)
from core.application.context import RequestContext
from core.application.coi_coverage_overrides import (
    GL_LIMITS_DEFAULT,
    WEB_GL_LIMITS_OPTIONS,
    CoiCoverageFormInput,
)
from core.application.coi_query import normalize_holder_names
from core.application.dto.coi import COI_DESC_FONT_DEFAULT, COI_DESC_FONT_SIZES, CoiPageRead
from core.application.errors import ApplicationValidationError, FieldError, ResourceNotFoundError
from core.application.job_operations import JobIdempotencyConflictError
from core.gmail_credentials import GmailAuthorizationRequired, GmailCredentialError
from web.pdfjs import pdfjs_available
from web.presenters.coi import (
    DEFAULT_WEB_COI_TYPE,
    create_coi_redirect_url,
    present_coi_job_gmail,
    present_coi_preview,
    present_coi_holder_search,
    present_create_coi,
    present_create_coi_job,
)
from web.presenters.gmail import load_gmail_status
from web.routes.shell import build_shell_context
from web.security.authorization import require_http_capability

router = APIRouter(tags=["create-coi"])
templates = Jinja2Templates(directory="web/templates")


def _parse_bool_form(raw: str | None) -> bool:
    return str(raw or "").strip().lower() in {"1", "true", "on", "yes"}


def _parse_coverage_form(
    *,
    has_general_liability: str = "",
    gl_limits_preset: str = "",
    has_auto_liability: str = "",
    liability_limit: str = "",
    has_cargo: str = "",
    cargo_limit: str = "",
    cargo_deductible: str = "",
    has_reefer: str = "",
    reefer_limit: str = "",
    reefer_deductible: str = "",
    comp_deductible: str = "",
    coll_deductible: str = "",
    gl_occurrence_limit: str = "",
    gl_fire_damage_limit: str = "",
    gl_med_exp_limit: str = "",
    gl_personal_adv_limit: str = "",
    gl_general_aggregate: str = "",
    gl_products_aggregate: str = "",
) -> CoiCoverageFormInput:
    preset = (gl_limits_preset or "").strip() or GL_LIMITS_DEFAULT
    if preset not in WEB_GL_LIMITS_OPTIONS:
        preset = GL_LIMITS_DEFAULT
    gl_custom_values = {
        "gl_occurrence_limit": (gl_occurrence_limit or "").strip(),
        "gl_fire_damage_limit": (gl_fire_damage_limit or "").strip(),
        "gl_med_exp_limit": (gl_med_exp_limit or "").strip(),
        "gl_personal_adv_limit": (gl_personal_adv_limit or "").strip(),
        "gl_general_aggregate": (gl_general_aggregate or "").strip(),
        "gl_products_aggregate": (gl_products_aggregate or "").strip(),
    }
    return CoiCoverageFormInput(
        has_general_liability=_parse_bool_form(has_general_liability),
        gl_limits_preset=preset,
        gl_custom_values=gl_custom_values,
        has_auto_liability=_parse_bool_form(has_auto_liability),
        liability_limit=(liability_limit or "").strip(),
        has_cargo=_parse_bool_form(has_cargo),
        cargo_limit=(cargo_limit or "").strip(),
        cargo_deductible=(cargo_deductible or "").strip(),
        has_reefer=_parse_bool_form(has_reefer),
        reefer_limit=(reefer_limit or "").strip(),
        reefer_deductible=(reefer_deductible or "").strip(),
        comp_deductible=(comp_deductible or "").strip(),
        coll_deductible=(coll_deductible or "").strip(),
    )


def _parse_insured_overrides(
    *,
    insured_name: str = "",
    insured_address: str = "",
    insured_city: str = "",
    insured_state_code: str = "",
    insured_zip: str = "",
    carrier_name: str = "",
    naic_number: str = "",
) -> dict[str, str]:
    """Certificate-only insured/carrier overlay; never written back to the policy row."""
    raw = {
        "insured_name": insured_name,
        "insured_address": insured_address,
        "insured_city": insured_city,
        "insured_state_code": insured_state_code,
        "insured_zip": insured_zip,
        "carrier_name": carrier_name,
        "naic_number": naic_number,
    }
    return {key: (value or "").strip() for key, value in raw.items() if (value or "").strip()}


def _parse_holder_overrides(
    *,
    holder_name: str = "",
    holder_address: str = "",
    holder_city: str = "",
    holder_state: str = "",
    holder_zip: str = "",
    holder_email: str = "",
) -> dict[str, str]:
    """Ad-hoc holder field edits for the current certificate only."""
    raw = {
        "name": holder_name,
        "address": holder_address,
        "city": holder_city,
        "state": holder_state,
        "zip": holder_zip,
        "email": holder_email,
    }
    return {key: (value or "").strip() for key, value in raw.items() if (value or "").strip()}


def _parse_policy_id(raw: str | int | None) -> int | None:
    if raw is None or raw == "":
        return None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise ApplicationValidationError(
            "A valid policy id is required.",
            field_errors=(FieldError("policy_id", "Enter a valid policy id."),),
        ) from None
    if value < 1:
        raise ApplicationValidationError(
            "A valid policy id is required.",
            field_errors=(FieldError("policy_id", "Enter a valid policy id."),),
        )
    return value


def _parse_vehicle_ids(raw: list[str] | None) -> list[int]:
    if not raw:
        return []
    parsed: list[int] = []
    seen: set[int] = set()
    for item in raw:
        text = str(item or "").strip()
        if not text:
            continue
        try:
            value = int(text)
        except (TypeError, ValueError):
            raise ApplicationValidationError(
                "One or more vehicles are not on this policy.",
                field_errors=(
                    FieldError("vehicle_id", "Choose vehicles from this policy only."),
                ),
            ) from None
        if value < 1 or value in seen:
            continue
        seen.add(value)
        parsed.append(value)
    return parsed


def _parse_desc_font_size(raw: str | int | None) -> int:
    try:
        value = int(raw) if raw not in (None, "") else COI_DESC_FONT_DEFAULT
    except (TypeError, ValueError):
        value = COI_DESC_FONT_DEFAULT
    return value if value in COI_DESC_FONT_SIZES else COI_DESC_FONT_DEFAULT


def _normalize_mode(raw: str | None) -> str:
    mode = (raw or "single").strip().lower()
    return mode if mode in {"single", "bulk"} else "single"


def _holders_from_query(raw: list[str] | None) -> tuple[str, ...]:
    if not raw:
        return ()
    return normalize_holder_names(*raw)


def _load_page(
    request: Request,
    context: RequestContext,
    *,
    policy_id: int | None,
    holders: tuple[str, ...],
    mode: str,
    query: str,
    holder_query: str = "",
    coi_type: str = DEFAULT_WEB_COI_TYPE,
    validation_errors: tuple[str, ...] = (),
    validation_warnings: tuple[str, ...] = (),
):
    with request.app.state.runtime.unit_of_work() as uow:
        page = request.app.state.runtime.coi_query(
            uow.session,
            actor=context.actor,
        ).build_page(
            policy_id=policy_id,
            holder_names=holders,
            mode=mode,
            search_query=query,
            holder_query=holder_query,
            coi_type=coi_type,
        )
    if validation_errors or validation_warnings:
        return CoiPageRead(
            mode=page.mode,
            search_query=page.search_query,
            selected_policy_id=page.selected_policy_id,
            selected_holder_name=page.selected_holder_name,
            selected_holder_names=page.selected_holder_names,
            policy=page.policy,
            holders=page.holders,
            holder_search_query=page.holder_search_query,
            holder_match_count=page.holder_match_count,
            holder_has_more=page.holder_has_more,
            holder_result_limit=page.holder_result_limit,
            search_results=page.search_results,
            compose=page.compose,
            notice=page.notice,
            missing_policy=page.missing_policy,
            validation_errors=validation_errors,
            validation_warnings=validation_warnings,
        )
    return page


def _current_preview_view(request: Request, context: RequestContext, policy_id: int | None):
    """Look up the operator's last-good draft preview for a policy, if any."""

    if policy_id is None:
        return present_coi_preview(None)
    try:
        with request.app.state.runtime.unit_of_work() as uow:
            preview = request.app.state.runtime.coi_composition(
                uow.session,
                actor=context.actor,
            ).get_preview(policy_id)
    except Exception:
        preview = None
    return present_coi_preview(preview)


def _render_create_coi(
    request: Request,
    context: RequestContext,
    page,
    *,
    notice: str = "",
    status_code: int = 200,
    preview=None,
    coi_type: str = DEFAULT_WEB_COI_TYPE,
    generated_job_uuid: str = "",
    generation_success: str = "",
    download_href: str = "",
    download_label: str = "",
    auto_download_href: str = "",
    can_draft_email: bool = False,
    draft_email_action: str = "",
    draft_email_label: str = "Draft email",
    draft_email_disabled_reason: str = "",
    draft_recipient: str = "",
    draft_status_message: str = "",
    draft_provider_url: str = "",
):
    view = present_create_coi(
        page,
        notice=notice,
        coi_type=coi_type,
        generated_job_uuid=generated_job_uuid,
        generation_success=generation_success,
        download_href=download_href,
        download_label=download_label,
        auto_download_href=auto_download_href,
        can_draft_email=can_draft_email,
        draft_email_action=draft_email_action,
        draft_email_label=draft_email_label,
        draft_email_disabled_reason=draft_email_disabled_reason,
        draft_recipient=draft_recipient,
        draft_status_message=draft_status_message,
        draft_provider_url=draft_provider_url,
    )
    resolved_preview = (
        preview if preview is not None else _current_preview_view(request, context, page.selected_policy_id)
    )
    if request.headers.get("HX-Request", "").lower() == "true":
        return templates.TemplateResponse(
            request=request,
            name="fragments/create_coi_workspace.html",
            context={
                "coi": view,
                "preview": resolved_preview,
                "pdfjs_available": pdfjs_available(),
                "csrf_token": request.state.web_session.csrf_token,
            },
            status_code=status_code,
        )
    shell = build_shell_context(request, context)
    shell.update(
        {
            "page_title": "Create COI",
            "coi": view,
            "preview": resolved_preview,
            "pdfjs_available": pdfjs_available(),
        }
    )
    return templates.TemplateResponse(
        request=request,
        name="pages/create_coi.html",
        context=shell,
        status_code=status_code,
    )


def _generation_result_for_job(
    request: Request,
    context: RequestContext,
    *,
    job_uuid: str,
    auto_download: bool,
    draft_notice: bool = False,
) -> dict[str, str | bool]:
    """Build create-page generation/download/draft fields for a ready job, or empty defaults."""
    empty: dict[str, str | bool] = {
        "generated_job_uuid": "",
        "generation_success": "",
        "download_href": "",
        "download_label": "",
        "auto_download_href": "",
        "can_draft_email": False,
        "draft_email_action": "",
        "draft_email_label": "Draft email",
        "draft_email_disabled_reason": "Generate a certificate first, then draft an email.",
        "draft_recipient": "",
        "draft_status_message": "",
        "draft_provider_url": "",
    }
    cleaned = (job_uuid or "").strip()
    if not cleaned:
        return empty

    with request.app.state.runtime.unit_of_work() as uow:
        detail = request.app.state.runtime.coi_composition(
            uow.session,
            actor=context.actor,
        ).job_detail(cleaned)
        if detail is None or detail.status != "succeeded" or not detail.artifact_ready:
            return empty
        is_bulk = detail.job_type == COI_GENERATE_BULK_ZIP_JOB_TYPE
        single_state = None
        if not is_bulk:
            try:
                single_state = request.app.state.runtime.coi_gmail_drafts(
                    uow.session,
                    actor=context.actor,
                    actor_user_id=context.user_id,
                ).single_draft_state(detail.job_uuid)
            except (ApplicationValidationError, ResourceNotFoundError):
                single_state = None
        shell_gmail = load_gmail_status(
            request.app.state.runtime,
            request.app.state.web_settings,
            context,
        )
        gmail_view = present_coi_job_gmail(
            job_uuid=detail.job_uuid,
            gmail_status=shell_gmail,
            is_bulk=is_bulk,
            single=single_state,
            bulk=None,
        )

    download_href = f"/coi/create/jobs/{detail.job_uuid}/artifact"
    download_label = "Download ZIP" if is_bulk else "Download PDF"
    success = "Certificate package generated." if is_bulk else "Certificate generated."
    if draft_notice and gmail_view.single and gmail_view.single.current:
        current = gmail_view.single.current
        if current.status == "succeeded":
            success = "Gmail draft created."
        elif current.error_message:
            success = current.error_message

    can_draft = bool(
        not is_bulk
        and gmail_view.connected
        and gmail_view.single
        and gmail_view.single.show_create_form
    )
    disabled_reason = ""
    if is_bulk:
        disabled_reason = "Bulk Gmail drafts are not available from this page yet."
    elif not gmail_view.connected:
        disabled_reason = "Connect Gmail above to draft an email."
    elif not (gmail_view.single and gmail_view.single.show_create_form):
        disabled_reason = "Generate a certificate first, then draft an email."

    draft_status = ""
    draft_url = ""
    if gmail_view.single and gmail_view.single.current:
        draft_status = gmail_view.single.current.status_label
        draft_url = gmail_view.single.current.provider_url

    return {
        "generated_job_uuid": detail.job_uuid,
        "generation_success": success,
        "download_href": download_href,
        "download_label": download_label,
        "auto_download_href": download_href if auto_download else "",
        "can_draft_email": can_draft,
        "draft_email_action": f"/coi/create/jobs/{detail.job_uuid}/gmail-draft",
        "draft_email_label": "Draft email",
        "draft_email_disabled_reason": disabled_reason,
        "draft_recipient": (gmail_view.single.default_recipient if gmail_view.single else "") or "",
        "draft_status_message": draft_status,
        "draft_provider_url": draft_url,
    }


def _load_job_gmail_view(
    request: Request,
    context: RequestContext,
    detail,
    *,
    gmail_status,
    batch_uuid: str = "",
    error: str = "",
):
    """Build the job page's Gmail draft panel; never raises on missing/ineligible state."""
    runtime = request.app.state.runtime
    is_bulk = detail.job_type == COI_GENERATE_BULK_ZIP_JOB_TYPE
    single_state = None
    bulk_state = None
    if detail.status == "succeeded" and detail.artifact_ready:
        try:
            with runtime.unit_of_work() as uow:
                service = runtime.coi_gmail_drafts(
                    uow.session,
                    actor=context.actor,
                    actor_user_id=context.user_id,
                )
                if is_bulk:
                    bulk_state = service.bulk_draft_state(detail.job_uuid, batch_uuid)
                else:
                    single_state = service.single_draft_state(detail.job_uuid)
        except (ApplicationValidationError, ResourceNotFoundError):
            pass
    return present_coi_job_gmail(
        job_uuid=detail.job_uuid,
        gmail_status=gmail_status,
        is_bulk=is_bulk,
        single=single_state,
        bulk=bulk_state,
        error=error,
    )


def _render_job_page(
    request: Request,
    context: RequestContext,
    detail,
    *,
    status_code: int = 200,
    batch_uuid: str = "",
    gmail_error: str = "",
):
    view = present_create_coi_job(detail)
    shell = build_shell_context(request, context)
    gmail_view = _load_job_gmail_view(
        request,
        context,
        detail,
        gmail_status=shell["gmail"],
        batch_uuid=batch_uuid,
        error=gmail_error,
    )
    shell.update(
        {
            "page_title": "COI artifact",
            "coi_job": view,
            "coi_job_gmail": gmail_view,
            "pdfjs_available": pdfjs_available(),
        }
    )
    return templates.TemplateResponse(
        request=request,
        name="pages/create_coi_job.html",
        context=shell,
        status_code=status_code,
    )


def _resolve_gmail_credentials(
    request: Request,
    context: RequestContext,
    session,
) -> tuple[dict | None, str, str]:
    """Return (credentials_info, account_email, error). credentials_info is None on any error."""
    settings = request.app.state.web_settings
    config = settings.gmail_oauth_config
    if config is None:
        return None, "", "Gmail is not configured for this deployment."
    if context.user_id is None:
        return None, "", "Sign in with Google to connect Gmail."
    runtime = request.app.state.runtime
    user = runtime.auth_workflow(session).current_user(context.user_id)
    if user is None or not user.google_subject:
        return None, "", "Sign in with Google to connect Gmail."
    credentials_service = runtime.gmail_credentials(
        session,
        oauth_config=config,
        encryption_key=settings.gmail_token_encryption_key,
    )
    try:
        credentials_info = credentials_service.get_credentials(
            context.user_id,
            expected_email=str(user.email),
            expected_subject=str(user.google_subject),
        )
        status = credentials_service.get_status(
            context.user_id,
            expected_email=str(user.email),
            expected_subject=str(user.google_subject),
        )
    except (GmailAuthorizationRequired, GmailCredentialError) as exc:
        return None, "", str(exc)
    return credentials_info, status.authorized_email or str(user.email), ""


@router.get("/coi/create", response_class=HTMLResponse)
def create_coi_page(
    request: Request,
    policy_id: str | None = None,
    holder: Annotated[list[str] | None, Query()] = None,
    mode: str = "single",
    query: str = "",
    job: str = "",
    download: str = "",
    draft: str = "",
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
):
    parsed_id = _parse_policy_id(policy_id) if policy_id not in (None, "") else None
    cleaned_mode = _normalize_mode(mode)
    holders = _holders_from_query(holder)
    page = _load_page(
        request,
        context,
        policy_id=parsed_id,
        holders=holders,
        mode=cleaned_mode,
        query=query,
    )
    notice = ""
    if page.missing_policy:
        notice = "That policy was not found. Search again or open Create COI from Dashboard."
    generation = _generation_result_for_job(
        request,
        context,
        job_uuid=job,
        auto_download=_parse_bool_form(download),
        draft_notice=_parse_bool_form(draft),
    )
    return _render_create_coi(
        request,
        context,
        page,
        notice=notice,
        **generation,
    )


@router.get("/coi/create/search", response_class=HTMLResponse)
def create_coi_search(
    request: Request,
    query: str = "",
    policy_id: str | None = None,
    holder: Annotated[list[str] | None, Query()] = None,
    mode: str = "single",
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
):
    parsed_id = _parse_policy_id(policy_id) if policy_id not in (None, "") else None
    page = _load_page(
        request,
        context,
        policy_id=parsed_id,
        holders=_holders_from_query(holder),
        mode=_normalize_mode(mode),
        query=query,
    )
    view = present_create_coi(page)
    return templates.TemplateResponse(
        request=request,
        name="fragments/create_coi_policy_search_results.html",
        context={
            "coi": view,
            "csrf_token": request.state.web_session.csrf_token,
        },
    )


@router.get("/coi/create/holder-search", response_class=HTMLResponse)
def create_coi_holder_search(
    request: Request,
    query: str = "",
    selected_holder: Annotated[list[str] | None, Query()] = None,
    policy_id: str | None = None,
    mode: str = "single",
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
):
    parsed_id = _parse_policy_id(policy_id) if policy_id not in (None, "") else None
    cleaned_mode = _normalize_mode(mode)
    selected = _holders_from_query(selected_holder)
    with request.app.state.runtime.unit_of_work() as uow:
        search = request.app.state.runtime.coi_query(
            uow.session,
            actor=context.actor,
        ).search_holders(
            query=query,
            selected_names=selected,
            limit=10,
        )
    picker = present_coi_holder_search(
        search,
        mode=cleaned_mode,
        policy_id=parsed_id,
    )
    return templates.TemplateResponse(
        request=request,
        name="fragments/create_coi_holder_results.html",
        context={
            "picker": picker,
            "csrf_token": request.state.web_session.csrf_token,
        },
        headers={"Vary": "HX-Request"},
    )


@router.post("/coi/create/select-policy")
def create_coi_select_policy(
    request: Request,
    policy_id: str = Form(...),
    holder: Annotated[list[str] | None, Form()] = None,
    mode: str = Form("single"),
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
):
    parsed_id = _parse_policy_id(policy_id)
    cleaned_mode = _normalize_mode(mode)
    holders = _holders_from_query(holder)
    with request.app.state.runtime.unit_of_work() as uow:
        page = request.app.state.runtime.coi_query(
            uow.session,
            actor=context.actor,
        ).build_page(
            policy_id=parsed_id,
            holder_names=holders,
            mode=cleaned_mode,
        )
    if page.missing_policy or page.policy is None:
        raise ApplicationValidationError(
            "That policy was not found.",
            field_errors=(FieldError("policy_id", "Select a policy from search results."),),
        )
    return RedirectResponse(
        create_coi_redirect_url(
            policy_id=page.selected_policy_id,
            holders=page.selected_holder_names,
            mode=cleaned_mode,
        ),
        status_code=303,
    )


@router.post("/coi/create/select-holder")
def create_coi_select_holder(
    request: Request,
    holder: str = Form(...),
    selected_holder: Annotated[list[str] | None, Form()] = None,
    policy_id: str = Form(""),
    mode: str = Form("single"),
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
):
    holder_name = (holder or "").strip()
    if not holder_name:
        raise ApplicationValidationError(
            "Select a certificate holder.",
            field_errors=(FieldError("holder", "Required."),),
        )
    parsed_id = _parse_policy_id(policy_id) if policy_id not in (None, "") else None
    cleaned_mode = _normalize_mode(mode)
    current = list(_holders_from_query(selected_holder))

    if cleaned_mode == "bulk":
        needle = holder_name.casefold()
        if any(name.casefold() == needle for name in current):
            next_holders = tuple(name for name in current if name.casefold() != needle)
        else:
            if len(current) >= MAX_BULK_HOLDERS:
                raise ApplicationValidationError(
                    f"Bulk generation is limited to {MAX_BULK_HOLDERS} holders.",
                    field_errors=(
                        FieldError(
                            "holder",
                            f"Select at most {MAX_BULK_HOLDERS} holders.",
                        ),
                    ),
                )
            next_holders = normalize_holder_names(*current, holder_name)
    else:
        next_holders = (holder_name,)

    with request.app.state.runtime.unit_of_work() as uow:
        page = request.app.state.runtime.coi_query(
            uow.session,
            actor=context.actor,
        ).build_page(
            policy_id=parsed_id,
            holder_names=next_holders,
            mode=cleaned_mode,
        )
    if cleaned_mode == "single" and not page.selected_holder_name:
        raise ApplicationValidationError(
            "That holder is not in the library.",
            field_errors=(FieldError("holder", "Choose a holder from the library."),),
        )
    if cleaned_mode == "bulk" and holder_name.casefold() not in {
        name.casefold() for name in page.selected_holder_names
    } and holder_name.casefold() not in {name.casefold() for name in current}:
        # Adding an unknown holder
        raise ApplicationValidationError(
            "That holder is not in the library.",
            field_errors=(FieldError("holder", "Choose a holder from the library."),),
        )
    return RedirectResponse(
        create_coi_redirect_url(
            policy_id=page.selected_policy_id,
            holders=page.selected_holder_names,
            mode=cleaned_mode,
        ),
        status_code=303,
    )


@router.post("/coi/create/holders", response_class=HTMLResponse)
def create_coi_add_holder(
    request: Request,
    name: str = Form(...),
    address: str = Form(""),
    city: str = Form(""),
    state: str = Form(""),
    zip_code: str = Form("", alias="zip"),
    email: str = Form(""),
    policy_id: str = Form(""),
    selected_holder: Annotated[list[str] | None, Form()] = None,
    mode: str = Form("single"),
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
):
    parsed_id = _parse_policy_id(policy_id) if policy_id not in (None, "") else None
    cleaned_mode = _normalize_mode(mode)
    current = list(_holders_from_query(selected_holder))

    with request.app.state.runtime.unit_of_work() as uow:
        saved = request.app.state.runtime.coi_query(
            uow.session,
            actor=context.actor,
        ).add_holder(
            name=name,
            address=address,
            city=city,
            state=state,
            zip_code=zip_code,
            email=email,
        )
        uow.commit()

    next_holders = (
        normalize_holder_names(*current, saved.name)
        if cleaned_mode == "bulk"
        else (saved.name,)
    )
    return RedirectResponse(
        create_coi_redirect_url(
            policy_id=parsed_id,
            holders=next_holders,
            mode=cleaned_mode,
        ),
        status_code=303,
    )


@router.post("/coi/create/compose-defaults", response_class=HTMLResponse)
def create_coi_compose_defaults(
    request: Request,
    policy_id: str = Form(...),
    holder: Annotated[list[str] | None, Form()] = None,
    mode: str = Form("single"),
    coi_type: str = Form(DEFAULT_WEB_COI_TYPE),
    description: str = Form(""),
    description_dirty: str = Form(""),
    reset_description: str = Form(""),
    desc_font_size: str = Form(""),
    vehicle_id: Annotated[list[str] | None, Form()] = None,
    has_general_liability: str = Form(""),
    gl_limits_preset: str = Form(""),
    has_auto_liability: str = Form(""),
    liability_limit: str = Form(""),
    has_cargo: str = Form(""),
    cargo_limit: str = Form(""),
    cargo_deductible: str = Form(""),
    has_reefer: str = Form(""),
    reefer_limit: str = Form(""),
    reefer_deductible: str = Form(""),
    comp_deductible: str = Form(""),
    coll_deductible: str = Form(""),
    gl_occurrence_limit: str = Form(""),
    gl_fire_damage_limit: str = Form(""),
    gl_med_exp_limit: str = Form(""),
    gl_personal_adv_limit: str = Form(""),
    gl_general_aggregate: str = Form(""),
    gl_products_aggregate: str = Form(""),
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
):
    parsed_id = _parse_policy_id(policy_id)
    cleaned_mode = _normalize_mode(mode)
    holders = _holders_from_query(holder)
    holder_name = holders[0] if holders else ""
    coverage = _parse_coverage_form(
        has_general_liability=has_general_liability,
        gl_limits_preset=gl_limits_preset,
        has_auto_liability=has_auto_liability,
        liability_limit=liability_limit,
        has_cargo=has_cargo,
        cargo_limit=cargo_limit,
        cargo_deductible=cargo_deductible,
        has_reefer=has_reefer,
        reefer_limit=reefer_limit,
        reefer_deductible=reefer_deductible,
        comp_deductible=comp_deductible,
        coll_deductible=coll_deductible,
        gl_occurrence_limit=gl_occurrence_limit,
        gl_fire_damage_limit=gl_fire_damage_limit,
        gl_med_exp_limit=gl_med_exp_limit,
        gl_personal_adv_limit=gl_personal_adv_limit,
        gl_general_aggregate=gl_general_aggregate,
        gl_products_aggregate=gl_products_aggregate,
    )
    vehicle_ids = _parse_vehicle_ids(vehicle_id)

    with request.app.state.runtime.unit_of_work() as uow:
        query_service = request.app.state.runtime.coi_query(uow.session, actor=context.actor)
        policy = query_service.portfolio.get_policy_by_id(parsed_id)
        if policy is None:
            raise ResourceNotFoundError("That policy was not found.")
        compose = query_service.build_reactive_compose(
            policy,
            coi_type=coi_type,
            holder_name=holder_name,
            selected_vehicle_ids=vehicle_ids,
            coverage=coverage,
            description=description,
            description_dirty=_parse_bool_form(description_dirty),
            desc_font_size=_parse_desc_font_size(desc_font_size),
            reset_description=_parse_bool_form(reset_description),
        )
        page = query_service.build_page(
            policy_id=parsed_id,
            holder_names=holders,
            mode=cleaned_mode,
        )
    view = present_create_coi(
        CoiPageRead(
            mode=page.mode,
            search_query=page.search_query,
            selected_policy_id=page.selected_policy_id,
            selected_holder_name=page.selected_holder_name,
            selected_holder_names=page.selected_holder_names,
            policy=page.policy,
            holders=page.holders,
            holder_search_query=page.holder_search_query,
            holder_match_count=page.holder_match_count,
            holder_has_more=page.holder_has_more,
            holder_result_limit=page.holder_result_limit,
            search_results=page.search_results,
            compose=compose,
        ),
        coi_type=coi_type,
    )
    fragment = (
        "fragments/create_coi_operations.html"
        if _parse_bool_form(reset_description)
        else "fragments/create_coi_coverage.html"
    )
    return templates.TemplateResponse(
        request=request,
        name=fragment,
        context={
            "coi": view,
            "csrf_token": request.state.web_session.csrf_token,
        },
    )


@router.post("/coi/create/preview", response_class=HTMLResponse)
def create_coi_preview(
    request: Request,
    policy_id: str = Form(""),
    holder: Annotated[list[str] | None, Form()] = None,
    mode: str = Form("single"),
    coi_type: str = Form(DEFAULT_WEB_COI_TYPE),
    description: str = Form(""),
    desc_font_size: str = Form(""),
    vehicle_id: Annotated[list[str] | None, Form()] = None,
    has_general_liability: str = Form(""),
    gl_limits_preset: str = Form(""),
    has_auto_liability: str = Form(""),
    liability_limit: str = Form(""),
    has_cargo: str = Form(""),
    cargo_limit: str = Form(""),
    cargo_deductible: str = Form(""),
    has_reefer: str = Form(""),
    reefer_limit: str = Form(""),
    reefer_deductible: str = Form(""),
    comp_deductible: str = Form(""),
    coll_deductible: str = Form(""),
    gl_occurrence_limit: str = Form(""),
    gl_fire_damage_limit: str = Form(""),
    gl_med_exp_limit: str = Form(""),
    gl_personal_adv_limit: str = Form(""),
    gl_general_aggregate: str = Form(""),
    gl_products_aggregate: str = Form(""),
    insured_name: str = Form(""),
    insured_address: str = Form(""),
    insured_city: str = Form(""),
    insured_state_code: str = Form(""),
    insured_zip: str = Form(""),
    carrier_name: str = Form(""),
    naic_number: str = Form(""),
    holder_name: str = Form(""),
    holder_address: str = Form(""),
    holder_city: str = Form(""),
    holder_state: str = Form(""),
    holder_zip: str = Form(""),
    holder_email: str = Form(""),
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
):
    """Debounced draft preview: validate + render into a replaceable per-actor artifact.

    Soft failures (validation errors, missing policy/holder) render an error banner in
    the preview fragment and keep the operator's last-good preview visible, rather than
    raising a page-level error response.
    """
    holders = _holders_from_query(holder)
    cleaned_mode = _normalize_mode(mode)
    preview_holder = holders[0] if holders else ""
    coverage = _parse_coverage_form(
        has_general_liability=has_general_liability,
        gl_limits_preset=gl_limits_preset,
        has_auto_liability=has_auto_liability,
        liability_limit=liability_limit,
        has_cargo=has_cargo,
        cargo_limit=cargo_limit,
        cargo_deductible=cargo_deductible,
        has_reefer=has_reefer,
        reefer_limit=reefer_limit,
        reefer_deductible=reefer_deductible,
        comp_deductible=comp_deductible,
        coll_deductible=coll_deductible,
        gl_occurrence_limit=gl_occurrence_limit,
        gl_fire_damage_limit=gl_fire_damage_limit,
        gl_med_exp_limit=gl_med_exp_limit,
        gl_personal_adv_limit=gl_personal_adv_limit,
        gl_general_aggregate=gl_general_aggregate,
        gl_products_aggregate=gl_products_aggregate,
    )
    insured_overrides = _parse_insured_overrides(
        insured_name=insured_name,
        insured_address=insured_address,
        insured_city=insured_city,
        insured_state_code=insured_state_code,
        insured_zip=insured_zip,
        carrier_name=carrier_name,
        naic_number=naic_number,
    )
    holder_overrides = _parse_holder_overrides(
        holder_name=holder_name,
        holder_address=holder_address,
        holder_city=holder_city,
        holder_state=holder_state,
        holder_zip=holder_zip,
        holder_email=holder_email,
    )
    desc = (description or "").strip() or None
    font_size = _parse_desc_font_size(desc_font_size)

    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    preview_read = None
    parsed_id: int | None = None
    missing_selection = False
    try:
        parsed_id = _parse_policy_id(policy_id) if policy_id not in (None, "") else None
        vehicle_ids = _parse_vehicle_ids(vehicle_id)
        if parsed_id is None:
            missing_selection = True
            raise ApplicationValidationError(
                "Select a policy to preview a certificate.",
                field_errors=(FieldError("policy_id", "Required."),),
            )
        if not preview_holder:
            missing_selection = True
            raise ApplicationValidationError(
                "Select a certificate holder to preview a certificate.",
                field_errors=(FieldError("holder", "Required."),),
            )
        with request.app.state.runtime.unit_of_work() as uow:
            composition = request.app.state.runtime.coi_composition(
                uow.session,
                actor=context.actor,
            )
            outcome = composition.generate_preview(
                policy_id=parsed_id,
                holder_name=preview_holder,
                coi_type=coi_type,
                desc_font_size=font_size,
                coverage=coverage,
                description=desc,
                vehicle_ids=vehicle_ids,
                insured_overrides=insured_overrides,
                holder_overrides=holder_overrides if cleaned_mode == "single" else None,
            )
            uow.commit()
        errors = outcome.validation.errors
        warnings = outcome.validation.warnings
        preview_read = outcome.preview
    except ApplicationValidationError as exc:
        messages = [str(exc.detail)]
        messages.extend(f"{item.field}: {item.message}" for item in exc.field_errors)
        errors = tuple(messages)
    except ResourceNotFoundError as exc:
        errors = (str(exc.detail),)

    if preview_read is None and errors and parsed_id is not None and not missing_selection:
        with request.app.state.runtime.unit_of_work() as uow:
            preview_read = request.app.state.runtime.coi_composition(
                uow.session,
                actor=context.actor,
            ).get_preview(parsed_id)
    preview_view = present_coi_preview(
        preview_read,
        errors=() if missing_selection else errors,
        warnings=warnings,
    )

    return templates.TemplateResponse(
        request=request,
        name="fragments/create_coi_preview.html",
        context={
            "preview": preview_view,
            "pdfjs_available": pdfjs_available(),
        },
        status_code=200 if missing_selection or not errors else 422,
    )


@router.get("/coi/create/preview/{job_uuid}/artifact")
def coi_preview_artifact(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
):
    with request.app.state.runtime.unit_of_work() as uow:
        composition = request.app.state.runtime.coi_composition(
            uow.session,
            actor=context.actor,
        )
        content, filename, content_type = composition.load_preview_bytes(job_uuid)
    safe_name = filename.replace('"', "")
    return Response(
        content=content,
        media_type=content_type,
        headers={
            "Content-Disposition": f'inline; filename="{safe_name}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Length": str(len(content)),
        },
    )


@router.post("/coi/create/generate")
def create_coi_generate(
    request: Request,
    policy_id: str = Form(...),
    holder: Annotated[list[str] | None, Form()] = None,
    mode: str = Form("single"),
    coi_type: str = Form(DEFAULT_WEB_COI_TYPE),
    idempotency_key: str = Form(""),
    description: str = Form(""),
    desc_font_size: str = Form(""),
    vehicle_id: Annotated[list[str] | None, Form()] = None,
    has_general_liability: str = Form(""),
    gl_limits_preset: str = Form(""),
    has_auto_liability: str = Form(""),
    liability_limit: str = Form(""),
    has_cargo: str = Form(""),
    cargo_limit: str = Form(""),
    cargo_deductible: str = Form(""),
    has_reefer: str = Form(""),
    reefer_limit: str = Form(""),
    reefer_deductible: str = Form(""),
    comp_deductible: str = Form(""),
    coll_deductible: str = Form(""),
    gl_occurrence_limit: str = Form(""),
    gl_fire_damage_limit: str = Form(""),
    gl_med_exp_limit: str = Form(""),
    gl_personal_adv_limit: str = Form(""),
    gl_general_aggregate: str = Form(""),
    gl_products_aggregate: str = Form(""),
    insured_name: str = Form(""),
    insured_address: str = Form(""),
    insured_city: str = Form(""),
    insured_state_code: str = Form(""),
    insured_zip: str = Form(""),
    carrier_name: str = Form(""),
    naic_number: str = Form(""),
    holder_name: str = Form(""),
    holder_address: str = Form(""),
    holder_city: str = Form(""),
    holder_state: str = Form(""),
    holder_zip: str = Form(""),
    holder_email: str = Form(""),
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
):
    parsed_id = _parse_policy_id(policy_id)
    assert parsed_id is not None
    holders = _holders_from_query(holder)
    cleaned_mode = _normalize_mode(mode)
    key = (idempotency_key or "").strip() or str(uuid4())
    coverage = _parse_coverage_form(
        has_general_liability=has_general_liability,
        gl_limits_preset=gl_limits_preset,
        has_auto_liability=has_auto_liability,
        liability_limit=liability_limit,
        has_cargo=has_cargo,
        cargo_limit=cargo_limit,
        cargo_deductible=cargo_deductible,
        has_reefer=has_reefer,
        reefer_limit=reefer_limit,
        reefer_deductible=reefer_deductible,
        comp_deductible=comp_deductible,
        coll_deductible=coll_deductible,
        gl_occurrence_limit=gl_occurrence_limit,
        gl_fire_damage_limit=gl_fire_damage_limit,
        gl_med_exp_limit=gl_med_exp_limit,
        gl_personal_adv_limit=gl_personal_adv_limit,
        gl_general_aggregate=gl_general_aggregate,
        gl_products_aggregate=gl_products_aggregate,
    )
    insured_overrides = _parse_insured_overrides(
        insured_name=insured_name,
        insured_address=insured_address,
        insured_city=insured_city,
        insured_state_code=insured_state_code,
        insured_zip=insured_zip,
        carrier_name=carrier_name,
        naic_number=naic_number,
    )
    holder_overrides = _parse_holder_overrides(
        holder_name=holder_name,
        holder_address=holder_address,
        holder_city=holder_city,
        holder_state=holder_state,
        holder_zip=holder_zip,
        holder_email=holder_email,
    )
    desc = (description or "").strip() or None
    font_size = _parse_desc_font_size(desc_font_size)
    try:
        vehicle_ids = _parse_vehicle_ids(vehicle_id)
        with request.app.state.runtime.unit_of_work() as uow:
            composition = request.app.state.runtime.coi_composition(
                uow.session,
                actor=context.actor,
            )
            if cleaned_mode == "bulk":
                outcome = composition.generate_bulk(
                    policy_id=parsed_id,
                    holder_names=holders,
                    coi_type=coi_type,
                    idempotency_key=key,
                    desc_font_size=font_size,
                    coverage=coverage,
                    description=desc,
                    vehicle_ids=vehicle_ids,
                    insured_overrides=insured_overrides,
                )
            else:
                if len(holders) != 1:
                    raise ApplicationValidationError(
                        "Select exactly one certificate holder.",
                        field_errors=(FieldError("holder", "Required."),),
                    )
                outcome = composition.generate_single(
                    policy_id=parsed_id,
                    holder_name=holders[0],
                    coi_type=coi_type,
                    idempotency_key=key,
                    desc_font_size=font_size,
                    coverage=coverage,
                    description=desc,
                    vehicle_ids=vehicle_ids,
                    insured_overrides=insured_overrides,
                    holder_overrides=holder_overrides,
                )
            uow.commit()
    except JobIdempotencyConflictError as exc:
        raise ApplicationValidationError(
            str(exc) or "The idempotency key was already used for different options.",
            field_errors=(FieldError("idempotency_key", "Conflict."),),
        ) from exc
    except ApplicationValidationError as exc:
        messages = [str(exc.detail)]
        messages.extend(f"{item.field}: {item.message}" for item in exc.field_errors)
        page = _load_page(
            request,
            context,
            policy_id=parsed_id,
            holders=holders,
            mode=cleaned_mode,
            query="",
            validation_errors=tuple(messages),
        )
        return _render_create_coi(
            request,
            context,
            page,
            notice="Fix the validation errors before generating a certificate.",
            status_code=422,
        )

    if outcome.job is None:
        page = _load_page(
            request,
            context,
            policy_id=parsed_id,
            holders=holders,
            mode=cleaned_mode,
            query="",
            validation_errors=outcome.validation.errors,
            validation_warnings=outcome.validation.warnings,
        )
        return _render_create_coi(
            request,
            context,
            page,
            notice="Fix the validation errors before generating a certificate.",
            status_code=422,
        )
    return RedirectResponse(
        create_coi_redirect_url(
            policy_id=parsed_id,
            holders=holders,
            mode=cleaned_mode,
            job_uuid=outcome.job.job_uuid,
            download=True,
        ),
        status_code=303,
    )


@router.get("/coi/create/jobs/{job_uuid}", response_class=HTMLResponse)
def create_coi_job_page(
    job_uuid: str,
    request: Request,
    batch_uuid: str = "",
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
):
    with request.app.state.runtime.unit_of_work() as uow:
        detail = request.app.state.runtime.coi_composition(
            uow.session,
            actor=context.actor,
        ).job_detail(job_uuid)
    if detail is None:
        raise ResourceNotFoundError("COI generation job was not found.")
    return _render_job_page(request, context, detail, batch_uuid=(batch_uuid or "").strip())


def _serve_coi_artifact(
    *,
    job_uuid: str,
    request: Request,
    context: RequestContext,
    disposition: str,
) -> Response:
    with request.app.state.runtime.unit_of_work() as uow:
        service = request.app.state.runtime.coi_composition(
            uow.session,
            actor=context.actor,
        )
        content, filename, content_type, artifact_uuid = service.load_ready_artifact_bytes(
            job_uuid,
            require_pdf=(disposition == "inline"),
        )
        if disposition == "attachment":
            service.record_download(
                job_uuid=job_uuid,
                artifact_uuid=artifact_uuid,
                byte_count=len(content),
            )
            uow.commit()
    safe_name = filename.replace('"', "")
    return Response(
        content=content,
        media_type=content_type,
        headers={
            "Content-Disposition": f'{disposition}; filename="{safe_name}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Length": str(len(content)),
        },
    )


@router.get("/coi/create/jobs/{job_uuid}/artifact")
def download_coi_job_artifact(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
):
    return _serve_coi_artifact(
        job_uuid=job_uuid,
        request=request,
        context=context,
        disposition="attachment",
    )


@router.get("/coi/create/jobs/{job_uuid}/preview")
def preview_coi_job_artifact(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
):
    return _serve_coi_artifact(
        job_uuid=job_uuid,
        request=request,
        context=context,
        disposition="inline",
    )


@router.post("/coi/create/jobs/{job_uuid}/gmail-draft", response_class=HTMLResponse)
def create_coi_job_gmail_draft(
    job_uuid: str,
    request: Request,
    recipient: str = Form(""),
    allow_blank_recipient: str = Form(""),
    ignored_uuid: str = Form(""),
    return_to: str = Form(""),
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
):
    """Create (or safely resume/retry) a single-COI Gmail draft. Idempotent per attachment."""
    require_capability(context, Capability.GMAIL_CONNECT)
    gmail_error = ""
    with request.app.state.runtime.unit_of_work() as uow:
        credentials_info, account_email, gmail_error = _resolve_gmail_credentials(
            request, context, uow.session
        )
        if credentials_info is not None:
            service = request.app.state.runtime.coi_gmail_drafts(
                uow.session,
                actor=context.actor,
                actor_user_id=context.user_id,
            )
            try:
                service.create_or_resume_single(
                    job_uuid,
                    sender_email=context.user_email or "",
                    recipient_text=recipient,
                    credentials_info=credentials_info,
                    account_email=account_email,
                    allow_blank_recipient=_parse_bool_form(allow_blank_recipient),
                    ignored_uuid=(ignored_uuid or "").strip() or None,
                )
            except ApplicationValidationError as exc:
                gmail_error = str(exc.detail)
        uow.commit()
        detail = request.app.state.runtime.coi_composition(
            uow.session,
            actor=context.actor,
        ).job_detail(job_uuid)
    if detail is None:
        raise ResourceNotFoundError("COI generation job was not found.")
    if (return_to or "").strip().lower() == "create":
        holders = detail.holder_names or (
            (detail.holder_name,) if detail.holder_name else ()
        )
        return RedirectResponse(
            create_coi_redirect_url(
                policy_id=detail.policy_id,
                holders=holders,
                mode="bulk" if detail.job_type == COI_GENERATE_BULK_ZIP_JOB_TYPE else "single",
                job_uuid=detail.job_uuid,
                draft=True,
            ),
            status_code=303,
        )
    return _render_job_page(request, context, detail, gmail_error=gmail_error)


@router.post("/coi/create/jobs/{job_uuid}/gmail-draft/reconcile", response_class=HTMLResponse)
def reconcile_coi_job_gmail_draft(
    job_uuid: str,
    request: Request,
    operation_uuid: str = Form(...),
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
):
    """Re-check an ambiguous single-COI draft's true Gmail status without duplicating it."""
    require_capability(context, Capability.GMAIL_CONNECT)
    gmail_error = ""
    with request.app.state.runtime.unit_of_work() as uow:
        credentials_info, account_email, gmail_error = _resolve_gmail_credentials(
            request, context, uow.session
        )
        if credentials_info is not None:
            service = request.app.state.runtime.coi_gmail_drafts(
                uow.session,
                actor=context.actor,
                actor_user_id=context.user_id,
            )
            try:
                service.reconcile_single(
                    job_uuid,
                    operation_uuid,
                    credentials_info=credentials_info,
                    account_email=account_email,
                )
            except (ApplicationValidationError, ResourceNotFoundError) as exc:
                gmail_error = str(exc.detail)
        uow.commit()
        detail = request.app.state.runtime.coi_composition(
            uow.session,
            actor=context.actor,
        ).job_detail(job_uuid)
    if detail is None:
        raise ResourceNotFoundError("COI generation job was not found.")
    return _render_job_page(request, context, detail, gmail_error=gmail_error)


@router.post("/coi/create/jobs/{job_uuid}/gmail-drafts/prepare", response_class=HTMLResponse)
def prepare_coi_job_gmail_drafts(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
):
    """Prepare one unconfirmed bulk Gmail draft per holder with a valid saved recipient."""
    require_capability(context, Capability.GMAIL_CONNECT)
    with request.app.state.runtime.unit_of_work() as uow:
        service = request.app.state.runtime.coi_gmail_drafts(
            uow.session,
            actor=context.actor,
            actor_user_id=context.user_id,
        )
        outcome = service.prepare_bulk(job_uuid, sender_email=context.user_email or "")
        uow.commit()
        detail = request.app.state.runtime.coi_composition(
            uow.session,
            actor=context.actor,
        ).job_detail(job_uuid)
    if detail is None:
        raise ResourceNotFoundError("COI generation job was not found.")
    return RedirectResponse(
        f"/coi/create/jobs/{job_uuid}?batch_uuid={outcome.batch_uuid}",
        status_code=303,
    )


@router.post("/coi/create/jobs/{job_uuid}/gmail-drafts/confirm", response_class=HTMLResponse)
def confirm_coi_job_gmail_drafts(
    job_uuid: str,
    request: Request,
    batch_uuid: str = Form(...),
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
):
    """Confirm a prepared bulk batch (or resume one interrupted mid-processing)."""
    require_capability(context, Capability.GMAIL_CONNECT)
    gmail_error = ""
    with request.app.state.runtime.unit_of_work() as uow:
        credentials_info, account_email, gmail_error = _resolve_gmail_credentials(
            request, context, uow.session
        )
        if credentials_info is not None:
            service = request.app.state.runtime.coi_gmail_drafts(
                uow.session,
                actor=context.actor,
                actor_user_id=context.user_id,
            )
            try:
                service.confirm_bulk(
                    job_uuid,
                    batch_uuid,
                    credentials_info=credentials_info,
                    account_email=account_email,
                )
            except (ApplicationValidationError, ResourceNotFoundError) as exc:
                gmail_error = str(exc.detail)
        uow.commit()
        detail = request.app.state.runtime.coi_composition(
            uow.session,
            actor=context.actor,
        ).job_detail(job_uuid)
    if detail is None:
        raise ResourceNotFoundError("COI generation job was not found.")
    return _render_job_page(request, context, detail, batch_uuid=batch_uuid, gmail_error=gmail_error)


@router.post("/coi/create/jobs/{job_uuid}/gmail-drafts/discard", response_class=HTMLResponse)
def discard_coi_job_gmail_drafts(
    job_uuid: str,
    request: Request,
    batch_uuid: str = Form(...),
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
):
    """Discard a prepared (not-yet-confirmed) bulk Gmail draft batch."""
    with request.app.state.runtime.unit_of_work() as uow:
        service = request.app.state.runtime.coi_gmail_drafts(
            uow.session,
            actor=context.actor,
            actor_user_id=context.user_id,
        )
        service.discard_bulk(job_uuid, batch_uuid)
        uow.commit()
    return RedirectResponse(f"/coi/create/jobs/{job_uuid}", status_code=303)
