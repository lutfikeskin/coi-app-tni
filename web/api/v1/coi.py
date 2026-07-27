"""Typed Create COI compose and delivery API for React clients."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request, Response

from core.application.authorization import Capability, require_capability
from core.application.coi_composition import COI_GENERATE_BULK_ZIP_JOB_TYPE, MAX_BULK_HOLDERS
from core.application.coi_coverage_overrides import (
    GL_LIMITS_DEFAULT,
    WEB_GL_LIMITS_OPTIONS,
    CoiCoverageFormInput,
)
from core.application.coi_query import normalize_holder_names
from core.application.context import RequestContext
from core.application.dto.coi import (
    COI_DESC_FONT_DEFAULT,
    COI_DESC_FONT_SIZES,
    COI_MODES,
    COI_TYPES,
    CoiComposeDefaults,
    CoiCompositionJobRead,
    CoiHolderOption,
    CoiPageRead,
    CoiPolicyContext,
    CoiPreviewRead,
)
from core.application.errors import (
    ApplicationValidationError,
    ConflictError,
    FieldError,
    ResourceNotFoundError,
)
from core.application.job_operations import JobIdempotencyConflictError
from core.gmail_credentials import GmailAuthorizationRequired, GmailCredentialError
from web.api.v1.schemas.coi import (
    CoiAddHolderRequest,
    CoiAddHolderResponse,
    CoiBulkGmailData,
    CoiComposeCoverageInput,
    CoiComposeData,
    CoiComposeRefreshData,
    CoiComposeRefreshRequest,
    CoiComposeRefreshResponse,
    CoiDeliveryRequest,
    CoiDriverItem,
    CoiGenerateData,
    CoiGenerateResponse,
    CoiGlCustomFieldData,
    CoiGmailActionResponse,
    CoiGmailBatchRequest,
    CoiGmailDraftRequest,
    CoiGmailDraftRowData,
    CoiGmailPrepareData,
    CoiGmailPrepareResponse,
    CoiGmailReconcileRequest,
    CoiHolderOptionData,
    CoiHolderSearchData,
    CoiHolderSearchResponse,
    CoiJobData,
    CoiJobGmailData,
    CoiJobResponse,
    CoiOption,
    CoiPolicyContextData,
    CoiPolicySearchItem,
    CoiPreviewArtifactData,
    CoiPreviewData,
    CoiPreviewResponse,
    CoiSingleGmailData,
    CoiValidateRequest,
    CoiValidationData,
    CoiValidationResponse,
    CoiVehicleOptionData,
    CoiWorkspaceData,
    CoiWorkspaceResponse,
)
from web.presenters.coi import present_coi_job_gmail
from web.presenters.gmail import load_gmail_status
from web.security.authorization import require_http_capability

router = APIRouter(prefix="/coi", tags=["api-v1-coi"])
DEFAULT_COI_TYPE = "Additional Insured"


def _normalize_mode(raw: str | None) -> str:
    cleaned = (raw or "single").strip().lower()
    return cleaned if cleaned in COI_MODES else "single"


def _normalize_coi_type(raw: str | None) -> str:
    cleaned = (raw or DEFAULT_COI_TYPE).strip() or DEFAULT_COI_TYPE
    return cleaned if cleaned in COI_TYPES else DEFAULT_COI_TYPE


def _coverage_input(body: CoiComposeCoverageInput) -> CoiCoverageFormInput:
    preset = (body.gl_limits_preset or "").strip() or GL_LIMITS_DEFAULT
    if preset not in WEB_GL_LIMITS_OPTIONS:
        preset = GL_LIMITS_DEFAULT
    return CoiCoverageFormInput(
        has_general_liability=body.has_general_liability,
        gl_limits_preset=preset,
        gl_custom_values={
            "gl_occurrence_limit": body.gl_occurrence_limit.strip(),
            "gl_fire_damage_limit": body.gl_fire_damage_limit.strip(),
            "gl_med_exp_limit": body.gl_med_exp_limit.strip(),
            "gl_personal_adv_limit": body.gl_personal_adv_limit.strip(),
            "gl_general_aggregate": body.gl_general_aggregate.strip(),
            "gl_products_aggregate": body.gl_products_aggregate.strip(),
        },
        has_auto_liability=body.has_auto_liability,
        liability_limit=body.liability_limit.strip(),
        has_cargo=body.has_cargo,
        cargo_limit=body.cargo_limit.strip(),
        cargo_deductible=body.cargo_deductible.strip(),
        has_reefer=body.has_reefer,
        reefer_limit=body.reefer_limit.strip(),
        reefer_deductible=body.reefer_deductible.strip(),
        comp_deductible=body.comp_deductible.strip(),
        coll_deductible=body.coll_deductible.strip(),
    )


def _holder_option(item: CoiHolderOption) -> CoiHolderOptionData:
    return CoiHolderOptionData(
        name=item.name,
        address_summary=item.address_summary,
        email=item.email,
        selected=item.selected,
    )


def _policy_context(policy: CoiPolicyContext) -> CoiPolicyContextData:
    return CoiPolicyContextData(
        policy_id=policy.policy_id,
        policy_number=policy.policy_number,
        insured_name=policy.insured_name,
        business_name=policy.business_name,
        carrier_name=policy.carrier_name,
        underwriter_name=policy.underwriter_name,
        naic_number=policy.naic_number,
        policy_type=policy.policy_type,
        status=policy.status,
        effective_date=policy.effective_date,
        expiration_date=policy.expiration_date,
        insured_address=policy.insured_address,
        insured_city=policy.insured_city,
        insured_state_code=policy.insured_state_code,
        insured_zip=policy.insured_zip,
        vehicle_count=policy.vehicle_count,
        driver_count=policy.driver_count,
        eligible=policy.eligible,
        drivers=[
            CoiDriverItem(
                full_name=driver.full_name,
                is_excluded=driver.is_excluded,
                license_number=driver.license_number,
            )
            for driver in policy.drivers
        ],
        ineligible_reason=policy.ineligible_reason,
    )


def _compose_data(
    compose: CoiComposeDefaults,
    *,
    insured_name: str = "",
    insured_address: str = "",
    insured_city: str = "",
    insured_state_code: str = "",
    insured_zip: str = "",
    carrier_name: str = "",
    naic_number: str = "",
    holder_name: str = "",
    holder_address: str = "",
    holder_city: str = "",
    holder_state: str = "",
    holder_zip: str = "",
    holder_email: str = "",
) -> CoiComposeData:
    return CoiComposeData(
        has_general_liability=compose.has_general_liability,
        gl_limits_preset=compose.gl_limits_preset,
        has_auto_liability=compose.has_auto_liability,
        liability_limit=compose.liability_limit,
        has_cargo=compose.has_cargo,
        cargo_limit=compose.cargo_limit,
        cargo_deductible=compose.cargo_deductible,
        has_reefer=compose.has_reefer,
        reefer_limit=compose.reefer_limit,
        reefer_deductible=compose.reefer_deductible,
        comp_deductible=compose.comp_deductible,
        coll_deductible=compose.coll_deductible,
        description=compose.description,
        description_dirty=compose.description_dirty,
        desc_font_size=compose.desc_font_size,
        cargo_disabled=compose.cargo_disabled,
        vehicles=[
            CoiVehicleOptionData(id=item.id, label=item.label, selected=item.selected)
            for item in compose.vehicles
        ],
        gl_custom_fields=[
            CoiGlCustomFieldData(name=item.name, label=item.label, value=item.value)
            for item in compose.gl_custom_fields
        ],
        extracted_has_general_liability=compose.extracted_has_general_liability,
        extracted_has_auto_liability=compose.extracted_has_auto_liability,
        extracted_has_cargo=compose.extracted_has_cargo,
        extracted_has_reefer=compose.extracted_has_reefer,
        insured_name=insured_name or compose.insured_name,
        insured_address=insured_address or compose.insured_address,
        insured_city=insured_city or compose.insured_city,
        insured_state_code=insured_state_code or compose.insured_state_code,
        insured_zip=insured_zip or compose.insured_zip,
        carrier_name=carrier_name or compose.carrier_name,
        naic_number=naic_number or compose.naic_number,
        holder_name=holder_name or compose.holder_name,
        holder_address=holder_address or compose.holder_address,
        holder_city=holder_city or compose.holder_city,
        holder_state=holder_state or compose.holder_state,
        holder_zip=holder_zip or compose.holder_zip,
        holder_email=holder_email or compose.holder_email,
    )


def _workspace_data(page: CoiPageRead, *, coi_type: str) -> CoiWorkspaceData:
    search_results: list[CoiPolicySearchItem] = []
    if page.search_results is not None:
        search_results = [
            CoiPolicySearchItem(
                id=item.id,
                policy_number=item.policy_number,
                insured_name=item.insured_name,
                carrier_name=item.carrier_name,
                status=item.status,
                expiration_date=item.expiration_date,
            )
            for item in page.search_results.items
        ]
    return CoiWorkspaceData(
        mode=page.mode,
        search_query=page.search_query,
        selected_policy_id=page.selected_policy_id,
        selected_holder_name=page.selected_holder_name,
        selected_holder_names=list(page.selected_holder_names),
        policy=_policy_context(page.policy) if page.policy is not None else None,
        holders=[_holder_option(item) for item in page.holders],
        holder_search_query=page.holder_search_query,
        holder_match_count=page.holder_match_count,
        holder_has_more=page.holder_has_more,
        holder_result_limit=page.holder_result_limit,
        search_results=search_results,
        compose=_compose_data(page.compose) if page.compose is not None else None,
        missing_policy=page.missing_policy,
        notice=page.notice,
        coi_type=coi_type,
        mode_options=[
            CoiOption(value="single", label="Single holder"),
            CoiOption(value="bulk", label="Bulk holders"),
        ],
        coi_type_options=[CoiOption(value=value, label=value) for value in sorted(COI_TYPES)],
        gl_limits_options=list(WEB_GL_LIMITS_OPTIONS),
        desc_font_sizes=list(COI_DESC_FONT_SIZES),
        max_bulk_holders=MAX_BULK_HOLDERS,
    )


def _insured_overrides(
    body: CoiComposeRefreshRequest | CoiValidateRequest | CoiDeliveryRequest,
) -> dict[str, str]:
    raw = {
        "insured_name": body.insured_name,
        "insured_address": body.insured_address,
        "insured_city": body.insured_city,
        "insured_state_code": body.insured_state_code,
        "insured_zip": body.insured_zip,
        "carrier_name": body.carrier_name,
        "naic_number": body.naic_number,
    }
    return {key: value.strip() for key, value in raw.items() if value.strip()}


def _holder_overrides(
    body: CoiComposeRefreshRequest | CoiValidateRequest | CoiDeliveryRequest,
) -> dict[str, str]:
    raw = {
        "name": body.holder_name,
        "address": body.holder_address,
        "city": body.holder_city,
        "state": body.holder_state,
        "zip": body.holder_zip,
        "email": body.holder_email,
    }
    return {key: value.strip() for key, value in raw.items() if value.strip()}


def _require_idempotency_key(raw: str) -> str:
    key = (raw or "").strip()
    if not key:
        raise ApplicationValidationError(
            "A valid idempotency key is required.",
            field_errors=(FieldError("Idempotency-Key", "Required."),),
        )
    return key


def _font_size(raw: int) -> int:
    return raw if raw in COI_DESC_FONT_SIZES else COI_DESC_FONT_DEFAULT


def _preview_artifact(preview: CoiPreviewRead) -> CoiPreviewArtifactData:
    return CoiPreviewArtifactData(
        job_uuid=preview.job_uuid,
        artifact_uuid=preview.artifact_uuid,
        filename=preview.filename,
        byte_count=preview.byte_count,
        content_type=preview.content_type,
        expires_at=preview.expires_at,
        artifact_href=f"/api/v1/coi/preview/{preview.job_uuid}/artifact",
    )


def _job_hrefs(detail: CoiCompositionJobRead) -> tuple[str | None, str | None]:
    if not detail.artifact_ready:
        return None, None
    download = f"/api/v1/coi/jobs/{detail.job_uuid}/artifact"
    preview = (
        f"/api/v1/coi/jobs/{detail.job_uuid}/preview" if detail.previewable else None
    )
    return download, preview


def _serialize_job(
    detail: CoiCompositionJobRead,
    *,
    gmail: CoiJobGmailData | None = None,
) -> CoiJobData:
    download_href, preview_href = _job_hrefs(detail)
    return CoiJobData(
        job_uuid=detail.job_uuid,
        status=detail.status,
        policy_id=detail.policy_id,
        policy_number=detail.policy_number,
        insured_name=detail.insured_name,
        holder_name=detail.holder_name,
        holder_names=list(detail.holder_names),
        coi_type=detail.coi_type,
        filename=detail.filename,
        warnings=list(detail.warnings),
        byte_count=detail.byte_count,
        expires_at=detail.expires_at,
        correlation_id=detail.correlation_id,
        artifact_ready=detail.artifact_ready,
        job_type=detail.job_type,
        content_type=detail.content_type,
        generated_count=detail.generated_count,
        failed_count=detail.failed_count,
        previewable=detail.previewable,
        created_at=detail.created_at,
        is_bulk=detail.job_type == COI_GENERATE_BULK_ZIP_JOB_TYPE,
        download_href=download_href,
        preview_href=preview_href,
        gmail=gmail,
    )


def _gmail_row(row) -> CoiGmailDraftRowData:
    return CoiGmailDraftRowData(
        operation_uuid=row.operation_uuid,
        holder_name=row.holder_name,
        recipient_display=row.recipient_display,
        status=row.status,
        status_label=row.status_label,
        error_message=row.error_message,
        provider_url=row.provider_url,
        can_retry=row.can_retry,
        can_reconcile=row.can_reconcile,
    )


def _serialize_gmail_view(view) -> CoiJobGmailData:
    single = None
    if view.single is not None:
        single = CoiSingleGmailData(
            job_uuid=view.single.job_uuid,
            holder_name=view.single.holder_name,
            default_recipient=view.single.default_recipient,
            default_subject=view.single.default_subject,
            default_body=view.single.default_body,
            current=_gmail_row(view.single.current) if view.single.current else None,
            history=[_gmail_row(item) for item in view.single.history],
            show_create_form=view.single.show_create_form,
            show_recipient_field=view.single.show_recipient_field,
            create_button_label=view.single.create_button_label,
            show_reconcile_form=view.single.show_reconcile_form,
            show_create_another_form=view.single.show_create_another_form,
        )
    bulk = None
    if view.bulk is not None:
        bulk = CoiBulkGmailData(
            job_uuid=view.bulk.job_uuid,
            holder_names=list(view.bulk.holder_names),
            batch_uuid=view.bulk.batch_uuid,
            prepared=view.bulk.prepared,
            rows=[_gmail_row(item) for item in view.bulk.rows],
            skipped_holders=list(view.bulk.skipped_holders),
            succeeded_count=view.bulk.succeeded_count,
            failed_count=view.bulk.failed_count,
            ambiguous_count=view.bulk.ambiguous_count,
            outstanding_count=view.bulk.outstanding_count,
            all_done=view.bulk.all_done,
        )
    disabled_reason = ""
    if not view.connected:
        disabled_reason = "Connect Gmail above to draft an email."
    elif not view.show_panel:
        disabled_reason = "Gmail drafts are unavailable for this job yet."
    return CoiJobGmailData(
        job_uuid=view.job_uuid,
        is_bulk=view.is_bulk,
        connected=view.connected,
        status_label=view.status_label,
        error=view.error,
        single=single,
        bulk=bulk,
        show_panel=view.show_panel,
        disabled_reason=disabled_reason,
    )


def _resolve_gmail_credentials(
    request: Request,
    context: RequestContext,
    session,
) -> tuple[dict | None, str, str]:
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


def _load_job_gmail(
    request: Request,
    context: RequestContext,
    detail: CoiCompositionJobRead,
    *,
    batch_uuid: str = "",
    error: str = "",
) -> CoiJobGmailData:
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
    gmail_status = load_gmail_status(
        runtime,
        request.app.state.web_settings,
        context,
    )
    view = present_coi_job_gmail(
        job_uuid=detail.job_uuid,
        gmail_status=gmail_status,
        is_bulk=is_bulk,
        single=single_state,
        bulk=bulk_state,
        error=error,
    )
    return _serialize_gmail_view(view)


def _serve_ready_artifact(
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


@router.get("/workspace", response_model=CoiWorkspaceResponse)
def get_coi_workspace(
    request: Request,
    policy_id: int | None = None,
    mode: str = "single",
    query: str = "",
    holder_query: str = "",
    coi_type: str = DEFAULT_COI_TYPE,
    holder: Annotated[list[str] | None, Query()] = None,
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
) -> CoiWorkspaceResponse:
    cleaned_mode = _normalize_mode(mode)
    cleaned_type = _normalize_coi_type(coi_type)
    holders = normalize_holder_names(*(holder or ()))
    if cleaned_mode == "single":
        holders = holders[:1]
    elif len(holders) > MAX_BULK_HOLDERS:
        raise ApplicationValidationError(
            f"Bulk generation is limited to {MAX_BULK_HOLDERS} holders.",
            field_errors=(
                FieldError("holder", f"Select at most {MAX_BULK_HOLDERS} holders."),
            ),
        )
    with request.app.state.runtime.unit_of_work() as uow:
        page = request.app.state.runtime.coi_query(
            uow.session,
            actor=context.actor,
        ).build_page(
            policy_id=policy_id,
            holder_names=holders,
            mode=cleaned_mode,
            search_query=query,
            holder_query=holder_query,
            coi_type=cleaned_type,
        )
    notice = page.notice
    if page.missing_policy:
        notice = "That policy was not found. Search again or open Create COI from Dashboard."
    data = _workspace_data(page, coi_type=cleaned_type)
    data.notice = notice
    return CoiWorkspaceResponse(data=data)


@router.get("/holders/search", response_model=CoiHolderSearchResponse)
def search_coi_holders(
    request: Request,
    query: str = "",
    selected_holder: Annotated[list[str] | None, Query()] = None,
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
) -> CoiHolderSearchResponse:
    with request.app.state.runtime.unit_of_work() as uow:
        result = request.app.state.runtime.coi_query(
            uow.session,
            actor=context.actor,
        ).search_holders(
            query=query,
            selected_names=normalize_holder_names(*(selected_holder or ())),
            limit=10,
        )
    return CoiHolderSearchResponse(
        data=CoiHolderSearchData(
            query=result.query,
            options=[_holder_option(item) for item in result.options],
            selected_names=list(result.selected_names),
            match_count=result.match_count,
            has_more=result.has_more,
            result_limit=result.result_limit,
        )
    )


@router.post("/holders", response_model=CoiAddHolderResponse)
def add_coi_holder(
    request: Request,
    body: CoiAddHolderRequest,
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
) -> CoiAddHolderResponse:
    with request.app.state.runtime.unit_of_work() as uow:
        saved = request.app.state.runtime.coi_query(
            uow.session,
            actor=context.actor,
        ).add_holder(
            name=body.name,
            address=body.address,
            city=body.city,
            state=body.state,
            zip_code=body.zip,
            email=body.email,
        )
        uow.commit()
    return CoiAddHolderResponse(data=_holder_option(saved))


@router.post("/compose/refresh", response_model=CoiComposeRefreshResponse)
def refresh_coi_compose(
    request: Request,
    body: CoiComposeRefreshRequest,
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
) -> CoiComposeRefreshResponse:
    cleaned_type = _normalize_coi_type(body.coi_type)
    holders = normalize_holder_names(*body.holders)
    holder_name = holders[0] if holders else (body.holder_name or "").strip()
    coverage = _coverage_input(body.coverage)
    font_size = (
        body.desc_font_size
        if body.desc_font_size in COI_DESC_FONT_SIZES
        else COI_DESC_FONT_DEFAULT
    )
    with request.app.state.runtime.unit_of_work() as uow:
        query_service = request.app.state.runtime.coi_query(
            uow.session,
            actor=context.actor,
        )
        policy = query_service.portfolio.get_policy_by_id(int(body.policy_id))
        if policy is None:
            raise ResourceNotFoundError("That policy was not found.")
        compose = query_service.build_reactive_compose(
            policy,
            coi_type=cleaned_type,
            holder_name=holder_name,
            selected_vehicle_ids=body.vehicle_ids,
            coverage=coverage,
            description=body.description,
            description_dirty=body.description_dirty,
            desc_font_size=font_size,
            reset_description=body.reset_description,
        )
    return CoiComposeRefreshResponse(
        data=CoiComposeRefreshData(
            coi_type=cleaned_type,
            compose=_compose_data(
                compose,
                insured_name=body.insured_name,
                insured_address=body.insured_address,
                insured_city=body.insured_city,
                insured_state_code=body.insured_state_code,
                insured_zip=body.insured_zip,
                carrier_name=body.carrier_name,
                naic_number=body.naic_number,
                holder_name=body.holder_name or holder_name,
                holder_address=body.holder_address,
                holder_city=body.holder_city,
                holder_state=body.holder_state,
                holder_zip=body.holder_zip,
                holder_email=body.holder_email,
            ),
        )
    )


@router.post("/validate", response_model=CoiValidationResponse)
def validate_coi_compose(
    request: Request,
    body: CoiValidateRequest,
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
) -> CoiValidationResponse:
    holders = normalize_holder_names(*body.holders)
    holder_name = holders[0] if holders else (body.holder_name or "").strip()
    with request.app.state.runtime.unit_of_work() as uow:
        result = request.app.state.runtime.coi_composition(
            uow.session,
            actor=context.actor,
        ).validate_compose(
            policy_id=int(body.policy_id),
            holder_name=holder_name,
            coi_type=body.coi_type,
            coverage=_coverage_input(body.coverage),
            description=body.description,
            selected_vehicle_ids=body.vehicle_ids,
            insured_overrides=_insured_overrides(body),
            holder_overrides=_holder_overrides(body),
        )
    return CoiValidationResponse(
        data=CoiValidationData(
            ok=result.ok,
            errors=list(result.errors),
            warnings=list(result.warnings),
        )
    )


@router.post("/preview", response_model=CoiPreviewResponse)
def preview_coi(
    request: Request,
    body: CoiDeliveryRequest,
    idempotency_key: str = Header(alias="Idempotency-Key"),
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
) -> CoiPreviewResponse:
    _require_idempotency_key(idempotency_key)
    cleaned_mode = _normalize_mode(body.mode)
    holders = normalize_holder_names(*body.holders)
    preview_holder = holders[0] if holders else (body.holder_name or "").strip()
    desc = (body.description or "").strip() or None
    errors: list[str] = []
    warnings: list[str] = []
    preview_read: CoiPreviewRead | None = None
    try:
        if not preview_holder:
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
                policy_id=int(body.policy_id),
                holder_name=preview_holder,
                coi_type=body.coi_type,
                desc_font_size=_font_size(body.desc_font_size),
                coverage=_coverage_input(body.coverage),
                description=desc,
                vehicle_ids=body.vehicle_ids,
                insured_overrides=_insured_overrides(body),
                holder_overrides=_holder_overrides(body) if cleaned_mode == "single" else None,
            )
            uow.commit()
            errors = list(outcome.validation.errors)
            warnings = list(outcome.validation.warnings)
            preview_read = outcome.preview
            if preview_read is None and errors:
                preview_read = composition.get_preview(int(body.policy_id))
    except ApplicationValidationError as exc:
        messages = [str(exc.detail)]
        messages.extend(f"{item.field}: {item.message}" for item in exc.field_errors)
        errors = messages
    except ResourceNotFoundError as exc:
        errors = [str(exc.detail)]
    return CoiPreviewResponse(
        data=CoiPreviewData(
            validation=CoiValidationData(
                ok=not errors,
                errors=errors,
                warnings=warnings,
            ),
            preview=_preview_artifact(preview_read) if preview_read is not None else None,
        )
    )


@router.get("/preview/{job_uuid}/artifact")
def get_coi_preview_artifact(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
) -> Response:
    with request.app.state.runtime.unit_of_work() as uow:
        content, filename, content_type = request.app.state.runtime.coi_composition(
            uow.session,
            actor=context.actor,
        ).load_preview_bytes(job_uuid)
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


@router.post("/generate", response_model=CoiGenerateResponse)
def generate_coi(
    request: Request,
    body: CoiDeliveryRequest,
    idempotency_key: str = Header(alias="Idempotency-Key"),
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
) -> CoiGenerateResponse:
    key = _require_idempotency_key(idempotency_key)
    cleaned_mode = _normalize_mode(body.mode)
    holders = normalize_holder_names(*body.holders)
    desc = (body.description or "").strip() or None
    try:
        with request.app.state.runtime.unit_of_work() as uow:
            composition = request.app.state.runtime.coi_composition(
                uow.session,
                actor=context.actor,
            )
            if cleaned_mode == "bulk":
                outcome = composition.generate_bulk(
                    policy_id=int(body.policy_id),
                    holder_names=holders,
                    coi_type=body.coi_type,
                    idempotency_key=key,
                    desc_font_size=_font_size(body.desc_font_size),
                    coverage=_coverage_input(body.coverage),
                    description=desc,
                    vehicle_ids=body.vehicle_ids,
                    insured_overrides=_insured_overrides(body),
                )
            else:
                if len(holders) != 1:
                    raise ApplicationValidationError(
                        "Select exactly one certificate holder.",
                        field_errors=(FieldError("holder", "Required."),),
                    )
                outcome = composition.generate_single(
                    policy_id=int(body.policy_id),
                    holder_name=holders[0],
                    coi_type=body.coi_type,
                    idempotency_key=key,
                    desc_font_size=_font_size(body.desc_font_size),
                    coverage=_coverage_input(body.coverage),
                    description=desc,
                    vehicle_ids=body.vehicle_ids,
                    insured_overrides=_insured_overrides(body),
                    holder_overrides=_holder_overrides(body),
                )
            uow.commit()
    except JobIdempotencyConflictError as exc:
        raise ConflictError(str(exc), error_code="idempotency.conflict") from exc

    validation = CoiValidationData(
        ok=outcome.job is not None and not outcome.validation.errors,
        errors=list(outcome.validation.errors),
        warnings=list(outcome.validation.warnings),
    )
    job = _serialize_job(outcome.job) if outcome.job is not None else None
    if job is None:
        raise ApplicationValidationError(
            validation.errors[0] if validation.errors else "Fix the validation errors before generating.",
            field_errors=tuple(FieldError("compose", message) for message in validation.errors[:5]),
        )
    return CoiGenerateResponse(data=CoiGenerateData(validation=validation, job=job))


@router.get("/jobs/{job_uuid}", response_model=CoiJobResponse)
def get_coi_job(
    job_uuid: str,
    request: Request,
    batch_uuid: str = "",
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
) -> CoiJobResponse:
    with request.app.state.runtime.unit_of_work() as uow:
        detail = request.app.state.runtime.coi_composition(
            uow.session,
            actor=context.actor,
        ).job_detail(job_uuid)
    if detail is None:
        raise ResourceNotFoundError("COI generation job was not found.")
    gmail = _load_job_gmail(
        request,
        context,
        detail,
        batch_uuid=(batch_uuid or "").strip(),
    )
    return CoiJobResponse(data=_serialize_job(detail, gmail=gmail))


@router.get("/jobs/{job_uuid}/artifact")
def download_coi_job_artifact(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
) -> Response:
    return _serve_ready_artifact(
        job_uuid=job_uuid,
        request=request,
        context=context,
        disposition="attachment",
    )


@router.get("/jobs/{job_uuid}/preview")
def preview_coi_job_artifact(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
) -> Response:
    return _serve_ready_artifact(
        job_uuid=job_uuid,
        request=request,
        context=context,
        disposition="inline",
    )


@router.post("/jobs/{job_uuid}/gmail-draft", response_model=CoiGmailActionResponse)
def create_coi_gmail_draft(
    job_uuid: str,
    body: CoiGmailDraftRequest,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
) -> CoiGmailActionResponse:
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
                    recipient_text=body.recipient,
                    credentials_info=credentials_info,
                    account_email=account_email,
                    allow_blank_recipient=body.allow_blank_recipient,
                    ignored_uuid=(body.ignored_uuid or "").strip() or None,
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
    return CoiGmailActionResponse(
        data=_load_job_gmail(request, context, detail, error=gmail_error)
    )


@router.post("/jobs/{job_uuid}/gmail-draft/reconcile", response_model=CoiGmailActionResponse)
def reconcile_coi_gmail_draft(
    job_uuid: str,
    body: CoiGmailReconcileRequest,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
) -> CoiGmailActionResponse:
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
                    body.operation_uuid,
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
    return CoiGmailActionResponse(
        data=_load_job_gmail(request, context, detail, error=gmail_error)
    )


@router.post("/jobs/{job_uuid}/gmail-drafts/prepare", response_model=CoiGmailPrepareResponse)
def prepare_coi_gmail_drafts(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
) -> CoiGmailPrepareResponse:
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
    gmail = _load_job_gmail(request, context, detail, batch_uuid=outcome.batch_uuid)
    return CoiGmailPrepareResponse(
        data=CoiGmailPrepareData(
            batch_uuid=outcome.batch_uuid,
            prepared_count=outcome.prepared_count,
            skipped=list(outcome.skipped),
            gmail=gmail,
        )
    )


@router.post("/jobs/{job_uuid}/gmail-drafts/confirm", response_model=CoiGmailActionResponse)
def confirm_coi_gmail_drafts(
    job_uuid: str,
    body: CoiGmailBatchRequest,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
) -> CoiGmailActionResponse:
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
                    body.batch_uuid,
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
    return CoiGmailActionResponse(
        data=_load_job_gmail(
            request,
            context,
            detail,
            batch_uuid=body.batch_uuid,
            error=gmail_error,
        )
    )


@router.post("/jobs/{job_uuid}/gmail-drafts/discard", response_model=CoiGmailActionResponse)
def discard_coi_gmail_drafts(
    job_uuid: str,
    body: CoiGmailBatchRequest,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
) -> CoiGmailActionResponse:
    with request.app.state.runtime.unit_of_work() as uow:
        service = request.app.state.runtime.coi_gmail_drafts(
            uow.session,
            actor=context.actor,
            actor_user_id=context.user_id,
        )
        service.discard_bulk(job_uuid, body.batch_uuid)
        uow.commit()
        detail = request.app.state.runtime.coi_composition(
            uow.session,
            actor=context.actor,
        ).job_detail(job_uuid)
    if detail is None:
        raise ResourceNotFoundError("COI generation job was not found.")
    return CoiGmailActionResponse(data=_load_job_gmail(request, context, detail))
