"""Create COI policy selection, holder library, and PDF/ZIP generation."""

from __future__ import annotations

from dataclasses import asdict, replace
from typing import Annotated
from urllib.parse import parse_qs, urlparse
from uuid import uuid4

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from core.application.authorization import Capability, require_capability
from core.application.coi_composition import (
    COI_GENERATE_BULK_ZIP_JOB_TYPE,
    MAX_BULK_HOLDERS,
)
from core.application.coi_coverage_overrides import (
    parse_bool_form,
    parse_coverage_form,
    parse_holder_overrides,
    parse_insured_overrides,
)
from core.application.coi_gmail_drafts import resolve_gmail_credentials
from core.application.coi_own_name import (
    COI_HOLDER_SOURCE_INSURED,
    OWN_NAME_COI_TYPE,
    is_own_name,
)
from core.application.coi_query import normalize_holder_names
from core.application.context import RequestContext
from core.application.dto.coi import (
    COI_DESC_FONT_DEFAULT,
    COI_DESC_FONT_SIZES,
    CoiHolderRecord,
    CoiPageRead,
)
from core.application.errors import (
    ApplicationValidationError,
    ConflictError,
    FieldError,
    ResourceNotFoundError,
)
from core.application.job_operations import JobIdempotencyConflictError
from web.htmx import HTMX_VARY_HEADERS, hx_target_id, wants_fragment_response
from web.pdfjs import pdfjs_available
from web.presenters.coi import (
    DEFAULT_WEB_COI_TYPE,
    create_coi_redirect_url,
    present_coi_holder_search,
    present_coi_job_gmail,
    present_coi_preview,
    present_create_coi,
    present_create_coi_generation_result,
    present_create_coi_job,
)
from web.presenters.gmail import load_gmail_status
from web.routes.shell import build_shell_context
from web.security.authorization import require_http_capability

router = APIRouter(tags=["create-coi"])
templates = Jinja2Templates(directory="web/templates")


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
                field_errors=(FieldError("vehicle_id", "Choose vehicles from this policy only."),),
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


def _is_htmx(request: Request) -> bool:
    return wants_fragment_response(request)


def _wants_gmail_fragment(request: Request) -> bool:
    return _is_htmx(request) and hx_target_id(request) == "create-coi-gmail-results"


def _selection_from_current_url(request: Request) -> tuple[int | None, tuple[str, ...], str]:
    """Read policy/holder/mode from HTMX's current page URL when a form omits them."""
    raw = (request.headers.get("HX-Current-URL") or "").strip()
    if not raw:
        return None, (), "single"
    parsed = urlparse(raw)
    if parsed.path.rstrip("/") != "/coi/create":
        return None, (), "single"
    query = parse_qs(parsed.query)
    policy_raw = (query.get("policy_id") or [""])[0]
    try:
        policy_id = _parse_policy_id(policy_raw) if policy_raw not in (None, "") else None
    except ApplicationValidationError:
        policy_id = None
    holders = _holders_from_query(query.get("holder"))
    mode = _normalize_mode((query.get("mode") or ["single"])[0])
    return policy_id, holders, mode


def _holder_source_from_current_url(request: Request) -> str:
    """Read the own-name holder flag from HTMX's current page URL."""
    raw = (request.headers.get("HX-Current-URL") or "").strip()
    parsed = urlparse(raw)
    if not raw or parsed.path.rstrip("/") != "/coi/create":
        return ""
    source = (parse_qs(parsed.query).get("holder_source") or [""])[0]
    return COI_HOLDER_SOURCE_INSURED if is_own_name(source) else ""


def _hx_workspace_response(response, *, push_url: str):
    response.headers["HX-Push-Url"] = push_url
    response.headers["Vary"] = HTMX_VARY_HEADERS
    return response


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
    holder_source: str = "",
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
            holder_source=holder_source,
        )
    if validation_errors or validation_warnings:
        return replace(
            page,
            validation_errors=validation_errors,
            validation_warnings=validation_warnings,
        )
    return page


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
    generation_error: str = "",
    download_href: str = "",
    download_label: str = "",
    auto_download_href: str = "",
    can_draft_email: bool = False,
    draft_email_action: str = "",
    draft_email_label: str = "Gmail Draft",
    draft_email_disabled_reason: str = "",
    draft_recipient: str = "",
    draft_status_message: str = "",
    draft_provider_url: str = "",
    holder_edit_values: CoiHolderRecord | None = None,
    holder_edit_errors: tuple[str, ...] = (),
):
    view = present_create_coi(
        page,
        notice=notice,
        coi_type=coi_type,
        generated_job_uuid=generated_job_uuid,
        generation_success=generation_success,
        generation_error=generation_error,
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
        holder_edit_values=holder_edit_values,
        holder_edit_errors=holder_edit_errors,
    )
    resolved_preview = preview if preview is not None else present_coi_preview(None)
    if _is_htmx(request):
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
            headers={"Vary": HTMX_VARY_HEADERS},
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
        headers={"Vary": HTMX_VARY_HEADERS},
    )


def _generation_result_for_job(
    request: Request,
    context: RequestContext,
    *,
    job_uuid: str,
    auto_download: bool,
) -> dict[str, str | bool]:
    """Load a ready job and format create-page generation/download/draft fields."""
    cleaned = (job_uuid or "").strip()
    if not cleaned:
        result = present_create_coi_generation_result(
            None,
            None,
            auto_download=False,
        )
        return asdict(result)

    with request.app.state.runtime.unit_of_work() as uow:
        detail = request.app.state.runtime.coi_composition(
            uow.session,
            actor=context.actor,
        ).job_detail(cleaned)
        if detail is None or detail.status != "succeeded" or not detail.artifact_ready:
            result = present_create_coi_generation_result(
                detail,
                None,
                auto_download=False,
            )
            return asdict(result)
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

    result = present_create_coi_generation_result(
        detail,
        gmail_view,
        auto_download=auto_download,
    )
    return asdict(result)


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
    draft_provider_url: str = "",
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
            "draft_provider_url": draft_provider_url,
        }
    )
    response = templates.TemplateResponse(
        request=request,
        name=(
            "fragments/create_coi_gmail_results.html"
            if _wants_gmail_fragment(request)
            else "pages/create_coi_job.html"
        ),
        context=shell,
        status_code=status_code,
    )
    response.headers["Vary"] = HTMX_VARY_HEADERS
    return response


def _resolve_gmail_credentials(
    request: Request,
    context: RequestContext,
    session,
) -> tuple[dict | None, str, str]:
    """Return (credentials_info, account_email, error). credentials_info is None on any error."""
    settings = request.app.state.web_settings
    return resolve_gmail_credentials(
        request.app.state.runtime,
        session,
        context.user_id,
        oauth_config=settings.gmail_oauth_config,
        encryption_key=settings.gmail_token_encryption_key,
    )


def _gmail_validation_error(request: Request, messages):
    return templates.TemplateResponse(
        request=request,
        name="fragments/create_coi_gmail_results.html",
        context={"inline_error": " ".join(messages)},
    )


def _create_coi_page_response(
    request: Request,
    context: RequestContext,
    *,
    policy_id: str | None,
    holder: list[str] | None,
    mode: str,
    query: str,
    job: str,
    download: str,
    holder_source: str = "",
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
        holder_source=holder_source,
    )
    notice = ""
    if page.missing_policy:
        notice = "That policy was not found. Search again or open Create COI from Dashboard."
    generation = _generation_result_for_job(
        request,
        context,
        job_uuid=job,
        auto_download=parse_bool_form(download),
    )
    return _render_create_coi(
        request,
        context,
        page,
        notice=notice,
        **generation,
    )


@router.get("/coi/create", response_class=HTMLResponse)
def create_coi_page(
    request: Request,
    policy_id: str | None = None,
    holder: Annotated[list[str] | None, Query()] = None,
    mode: str = "single",
    query: str = "",
    job: str = "",
    download: str = "",
    holder_source: str = "",
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
):
    return _create_coi_page_response(
        request,
        context,
        policy_id=policy_id,
        holder=holder,
        mode=mode,
        query=query,
        job=job,
        download=download,
        holder_source=holder_source,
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
    url_policy_id, url_holders, url_mode = _selection_from_current_url(request)
    if parsed_id is None:
        parsed_id = url_policy_id
    if not selected:
        selected = url_holders
    if "mode" not in request.query_params:
        cleaned_mode = url_mode
    with request.app.state.runtime.unit_of_work() as uow:
        search = request.app.state.runtime.coi_query(
            uow.session,
            actor=context.actor,
        ).search_holders(
            policy_id=parsed_id,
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
    holder_source: str = Form(""),
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
):
    parsed_id = _parse_policy_id(policy_id)
    cleaned_mode = _normalize_mode(mode)
    holders = _holders_from_query(holder)
    _url_policy_id, url_holders, _url_mode = _selection_from_current_url(request)
    if not holders:
        holders = url_holders
    if not holders and not holder_source:
        holder_source = _holder_source_from_current_url(request)
    with request.app.state.runtime.unit_of_work() as uow:
        page = request.app.state.runtime.coi_query(
            uow.session,
            actor=context.actor,
        ).build_page(
            policy_id=parsed_id,
            holder_names=holders,
            mode=cleaned_mode,
            auto_select_recent=False,
            holder_source=holder_source,
        )
    if page.missing_policy or page.policy is None:
        raise ApplicationValidationError(
            "That policy was not found.",
            field_errors=(FieldError("policy_id", "Select a policy from search results."),),
        )
    redirect_url = create_coi_redirect_url(
        policy_id=page.selected_policy_id,
        holders=page.selected_holder_names,
        mode=cleaned_mode,
        holder_source=page.holder_source,
    )
    if _is_htmx(request):
        return _hx_workspace_response(
            _render_create_coi(request, context, page),
            push_url=redirect_url,
        )
    return RedirectResponse(redirect_url, status_code=303)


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
    url_policy_id, url_holders, _url_mode = _selection_from_current_url(request)
    if parsed_id is None:
        parsed_id = url_policy_id
    if not current:
        current = list(url_holders)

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
            auto_select_recent=False,
        )
    if cleaned_mode == "single" and not page.selected_holder_name:
        raise ApplicationValidationError(
            "That holder is not in the library.",
            field_errors=(FieldError("holder", "Choose a holder from the library."),),
        )
    if (
        cleaned_mode == "bulk"
        and holder_name.casefold() not in {name.casefold() for name in page.selected_holder_names}
        and holder_name.casefold() not in {name.casefold() for name in current}
    ):
        # Adding an unknown holder
        raise ApplicationValidationError(
            "That holder is not in the library.",
            field_errors=(FieldError("holder", "Choose a holder from the library."),),
        )
    redirect_url = create_coi_redirect_url(
        policy_id=page.selected_policy_id,
        holders=page.selected_holder_names,
        mode=cleaned_mode,
    )
    if _is_htmx(request):
        return _hx_workspace_response(
            _render_create_coi(request, context, page),
            push_url=redirect_url,
        )
    return RedirectResponse(redirect_url, status_code=303)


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
            policy_id=parsed_id,
            name=name,
            address=address,
            city=city,
            state=state,
            zip_code=zip_code,
            email=email,
        )
        uow.commit()

    next_holders = (
        normalize_holder_names(*current, saved.name) if cleaned_mode == "bulk" else (saved.name,)
    )
    return RedirectResponse(
        create_coi_redirect_url(
            policy_id=parsed_id,
            holders=next_holders,
            mode=cleaned_mode,
        ),
        status_code=303,
    )


@router.post("/coi/create/holders/edit", response_class=HTMLResponse)
def create_coi_edit_holder(
    request: Request,
    original_name: str = Form(...),
    name: str = Form(""),
    address: str = Form(""),
    city: str = Form(""),
    state: str = Form(""),
    zip_code: str = Form("", alias="zip"),
    email: str = Form(""),
    expected_name: str = Form(""),
    expected_address: str = Form(""),
    expected_city: str = Form(""),
    expected_state: str = Form(""),
    expected_zip: str = Form(""),
    expected_email: str = Form(""),
    policy_id: str = Form(""),
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
):
    """Save the selected library holder's name, address and email.

    Certificates already issued keep the holder text they were issued with.
    A refused edit re-renders the page with the form open and the typed values.
    """
    parsed_id = _parse_policy_id(policy_id) if policy_id not in (None, "") else None
    original = (original_name or "").strip()
    expected = {
        "name": expected_name,
        "address": expected_address,
        "city": expected_city,
        "state": expected_state,
        "zip": expected_zip,
        "email": expected_email,
    }
    try:
        with request.app.state.runtime.unit_of_work() as uow:
            saved = request.app.state.runtime.coi_query(
                uow.session,
                actor=context.actor,
            ).edit_holder(
                policy_id=parsed_id,
                original_name=original,
                name=name,
                address=address,
                city=city,
                state=state,
                zip_code=zip_code,
                email=email,
                expected=expected,
            )
            uow.commit()
    except (ApplicationValidationError, ConflictError) as exc:
        page = _load_page(
            request,
            context,
            policy_id=parsed_id,
            holders=(original,) if original else (),
            mode="single",
            query="",
        )
        vanished = page.selected_holder_record is None and bool(original)
        detail = str(exc.detail)
        # The service wording ("Prepare it again") is the assistant's; say it for the form.
        if vanished:
            detail = (
                "Someone renamed or removed this holder after you opened the form. Your "
                "entries are kept below so you can copy them; Cancel and choose the holder "
                "again, or add it as a new holder."
            )
            # Keep the form on screen with what it showed, so the typed values survive.
            page = replace(
                page,
                selected_holder_record=CoiHolderRecord(
                    name=expected_name.strip() or original,
                    address=expected_address.strip(),
                    city=expected_city.strip(),
                    state=expected_state.strip(),
                    zip=expected_zip.strip(),
                    email=expected_email.strip(),
                ),
            )
        elif isinstance(exc, ConflictError):
            detail = (
                "Someone changed this holder after you opened the form. Your entries are "
                "kept below; Cancel shows the saved details, or save again to replace them."
            )
        messages = (detail, *(item.message for item in exc.field_errors))
        return _render_create_coi(
            request,
            context,
            page,
            notice="The holder was not saved. " + detail,
            status_code=409 if isinstance(exc, ConflictError) else 422,
            holder_edit_values=CoiHolderRecord(
                name=name.strip(),
                address=address.strip(),
                city=city.strip(),
                state=state.strip(),
                zip=zip_code.strip(),
                email=email.strip(),
            ),
            holder_edit_errors=messages,
        )

    return RedirectResponse(
        create_coi_redirect_url(policy_id=parsed_id, holders=(saved.name,), mode="single"),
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
    ntl_source: str = Form(""),
    gl_source: str = Form(""),
    include_physical_damage: str = Form(""),
    comp_deductible: str = Form(""),
    coll_deductible: str = Form(""),
    gl_occurrence_limit: str = Form(""),
    gl_fire_damage_limit: str = Form(""),
    gl_med_exp_limit: str = Form(""),
    gl_personal_adv_limit: str = Form(""),
    gl_general_aggregate: str = Form(""),
    gl_products_aggregate: str = Form(""),
    holder_source: str = Form(""),
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
):
    parsed_id = _parse_policy_id(policy_id)
    cleaned_mode = _normalize_mode(mode)
    holders = _holders_from_query(holder)
    holder_name = holders[0] if holders else ""
    if cleaned_mode == "single" and is_own_name(holder_source):
        coi_type = OWN_NAME_COI_TYPE
    coverage = parse_coverage_form(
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
        ntl_source=ntl_source,
        gl_source=gl_source,
        include_physical_damage=include_physical_damage,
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
            description_dirty=parse_bool_form(description_dirty),
            desc_font_size=_parse_desc_font_size(desc_font_size),
            reset_description=parse_bool_form(reset_description),
        )
        page = query_service.build_page(
            policy_id=parsed_id,
            holder_names=holders,
            mode=cleaned_mode,
            holder_source=holder_source,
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
            holder_source=page.holder_source,
        ),
        coi_type=coi_type,
    )
    hx_target = hx_target_id(request)
    if not hx_target:
        hx_target = (
            "create-coi-operations-section"
            if parse_bool_form(reset_description)
            else "create-coi-coverage-section"
        )
    return templates.TemplateResponse(
        request=request,
        name="fragments/create_coi_compose_reactive.html",
        context={
            "coi": view,
            "csrf_token": request.state.web_session.csrf_token,
            "coverage_oob": hx_target != "create-coi-coverage-section",
            "operations_oob": hx_target != "create-coi-operations-section",
            "vehicles_oob": hx_target != "create-coi-lienholder-vehicles",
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
    ntl_source: str = Form(""),
    gl_source: str = Form(""),
    include_physical_damage: str = Form(""),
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
    holder_email_present: str = Form(""),
    holder_source: str = Form(""),
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
):
    """Render only the submitted selections; invalid selections leave no draft visible."""
    holders = _holders_from_query(holder)
    cleaned_mode = _normalize_mode(mode)
    preview_holder = holders[0] if holders else ""
    coverage = parse_coverage_form(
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
        ntl_source=ntl_source,
        gl_source=gl_source,
        include_physical_damage=include_physical_damage,
        comp_deductible=comp_deductible,
        coll_deductible=coll_deductible,
        gl_occurrence_limit=gl_occurrence_limit,
        gl_fire_damage_limit=gl_fire_damage_limit,
        gl_med_exp_limit=gl_med_exp_limit,
        gl_personal_adv_limit=gl_personal_adv_limit,
        gl_general_aggregate=gl_general_aggregate,
        gl_products_aggregate=gl_products_aggregate,
    )
    insured_overrides = parse_insured_overrides(
        insured_name=insured_name,
        insured_address=insured_address,
        insured_city=insured_city,
        insured_state_code=insured_state_code,
        insured_zip=insured_zip,
        carrier_name=carrier_name,
        naic_number=naic_number,
    )
    holder_overrides = parse_holder_overrides(
        holder_name=holder_name,
        holder_address=holder_address,
        holder_city=holder_city,
        holder_state=holder_state,
        holder_zip=holder_zip,
        holder_email=holder_email,
    )
    if holder_email_present:
        holder_overrides["email"] = holder_email.strip()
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
        form_missing_policy = parsed_id is None
        if form_missing_policy:
            url_policy_id, url_holders, _url_mode = _selection_from_current_url(request)
            parsed_id = url_policy_id
            if not preview_holder:
                preview_holder = url_holders[0] if url_holders else ""
            if not preview_holder and not holder_source:
                holder_source = _holder_source_from_current_url(request)
        own_name = cleaned_mode == "single" and is_own_name(holder_source)
        if parsed_id is None:
            missing_selection = True
            raise ApplicationValidationError(
                "Select a policy to preview a certificate.",
                field_errors=(FieldError("policy_id", "Required."),),
            )
        if not preview_holder and not own_name:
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
                holder_source=COI_HOLDER_SOURCE_INSURED if own_name else "",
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
            "mode": cleaned_mode,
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


@router.get("/coi/create/preview/{job_uuid}/artifact/download")
def download_coi_preview_artifact(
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
            "Content-Disposition": f'attachment; filename="{safe_name}"',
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
    ntl_source: str = Form(""),
    gl_source: str = Form(""),
    include_physical_damage: str = Form(""),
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
    holder_email_present: str = Form(""),
    delivery_action: str = Form(""),
    holder_source: str = Form(""),
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
):
    parsed_id = _parse_policy_id(policy_id)
    assert parsed_id is not None
    holders = _holders_from_query(holder)
    cleaned_mode = _normalize_mode(mode)
    own_name = cleaned_mode == "single" and is_own_name(holder_source)
    page_holder_source = COI_HOLDER_SOURCE_INSURED if own_name else ""
    wants_draft = (delivery_action or "").strip().lower() == "draft"
    if wants_draft:
        require_capability(context, Capability.GMAIL_CONNECT)
    key = (idempotency_key or "").strip() or str(uuid4())
    coverage = parse_coverage_form(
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
        ntl_source=ntl_source,
        gl_source=gl_source,
        include_physical_damage=include_physical_damage,
        comp_deductible=comp_deductible,
        coll_deductible=coll_deductible,
        gl_occurrence_limit=gl_occurrence_limit,
        gl_fire_damage_limit=gl_fire_damage_limit,
        gl_med_exp_limit=gl_med_exp_limit,
        gl_personal_adv_limit=gl_personal_adv_limit,
        gl_general_aggregate=gl_general_aggregate,
        gl_products_aggregate=gl_products_aggregate,
    )
    insured_overrides = parse_insured_overrides(
        insured_name=insured_name,
        insured_address=insured_address,
        insured_city=insured_city,
        insured_state_code=insured_state_code,
        insured_zip=insured_zip,
        carrier_name=carrier_name,
        naic_number=naic_number,
    )
    holder_overrides = parse_holder_overrides(
        holder_name=holder_name,
        holder_address=holder_address,
        holder_city=holder_city,
        holder_state=holder_state,
        holder_zip=holder_zip,
        holder_email=holder_email,
    )
    if holder_email_present:
        holder_overrides["email"] = holder_email.strip()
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
                if len(holders) != 1 and not own_name:
                    raise ApplicationValidationError(
                        "Select exactly one certificate holder.",
                        field_errors=(FieldError("holder", "Required."),),
                    )
                outcome = composition.generate_single(
                    policy_id=parsed_id,
                    holder_name="" if own_name else holders[0],
                    holder_source=page_holder_source,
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
        if _wants_gmail_fragment(request):
            return _gmail_validation_error(request, messages)
        page = _load_page(
            request,
            context,
            policy_id=parsed_id,
            holders=holders,
            mode=cleaned_mode,
            query="",
            validation_errors=tuple(messages),
            holder_source=page_holder_source,
        )
        return _render_create_coi(
            request,
            context,
            page,
            notice="Fix the validation errors before generating a certificate.",
            status_code=422,
        )

    if outcome.job is None:
        if _wants_gmail_fragment(request):
            return _gmail_validation_error(request, outcome.validation.errors)
        page = _load_page(
            request,
            context,
            policy_id=parsed_id,
            holders=holders,
            mode=cleaned_mode,
            query="",
            validation_errors=outcome.validation.errors,
            validation_warnings=outcome.validation.warnings,
            holder_source=page_holder_source,
        )
        return _render_create_coi(
            request,
            context,
            page,
            notice="Fix the validation errors before generating a certificate.",
            status_code=422,
        )
    if (
        delivery_action == "download"
        and outcome.job.status == "succeeded"
        and not outcome.job.failed_count
    ):
        return RedirectResponse(
            url=f"/coi/create/jobs/{outcome.job.job_uuid}/artifact", status_code=303
        )
    if wants_draft:
        if cleaned_mode == "bulk":
            return prepare_coi_job_gmail_drafts(outcome.job.job_uuid, request, context)
        gmail_error = ""
        result = None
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
                    result = service.create_or_resume_single(
                        outcome.job.job_uuid,
                        sender_email=context.user_email or "",
                        credentials_info=credentials_info,
                        account_email=account_email,
                        allow_blank_recipient=True,
                    )
                except ApplicationValidationError as exc:
                    gmail_error = str(exc.detail)
            uow.commit()
        return _render_job_page(
            request,
            context,
            outcome.job,
            gmail_error=gmail_error,
            draft_provider_url=(
                result.provider_url if result is not None and result.status == "succeeded" else ""
            ),
        )

    return RedirectResponse(
        create_coi_redirect_url(
            policy_id=parsed_id,
            holders=holders,
            mode=cleaned_mode,
            job_uuid=outcome.job.job_uuid,
            download=True,
            holder_source=page_holder_source,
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
                content=content,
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
    recipient_present: str = Form(""),
    allow_blank_recipient: str = Form(""),
    ignored_uuid: str = Form(""),
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
):
    """Create (or safely resume/retry) a single-COI Gmail draft. Idempotent per attachment."""
    require_capability(context, Capability.GMAIL_CONNECT)
    gmail_error = ""
    result = None
    recipient_text = recipient if (recipient_present or recipient) else None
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
                result = service.create_or_resume_single(
                    job_uuid,
                    sender_email=context.user_email or "",
                    recipient_text=recipient_text,
                    credentials_info=credentials_info,
                    account_email=account_email,
                    allow_blank_recipient=parse_bool_form(allow_blank_recipient),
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
    return _render_job_page(
        request,
        context,
        detail,
        gmail_error=gmail_error,
        draft_provider_url=(
            result.provider_url if result is not None and result.status == "succeeded" else ""
        ),
    )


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
    if _wants_gmail_fragment(request):
        return _render_job_page(request, context, detail, batch_uuid=outcome.batch_uuid)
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
    return _render_job_page(
        request, context, detail, batch_uuid=batch_uuid, gmail_error=gmail_error
    )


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
        detail = request.app.state.runtime.coi_composition(
            uow.session,
            actor=context.actor,
        ).job_detail(job_uuid)
    if _wants_gmail_fragment(request) and detail is not None:
        return _render_job_page(request, context, detail)
    return RedirectResponse(f"/coi/create/jobs/{job_uuid}", status_code=303)
