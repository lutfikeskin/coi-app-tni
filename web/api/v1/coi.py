"""Typed Create COI compose API for React clients (no PDF generation or Gmail)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from core.application.authorization import Capability
from core.application.coi_composition import MAX_BULK_HOLDERS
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
    CoiHolderOption,
    CoiPageRead,
    CoiPolicyContext,
)
from core.application.errors import ApplicationValidationError, FieldError, ResourceNotFoundError
from web.api.v1.schemas.coi import (
    CoiAddHolderRequest,
    CoiAddHolderResponse,
    CoiComposeCoverageInput,
    CoiComposeData,
    CoiComposeRefreshData,
    CoiComposeRefreshRequest,
    CoiComposeRefreshResponse,
    CoiDriverItem,
    CoiGlCustomFieldData,
    CoiHolderOptionData,
    CoiHolderSearchData,
    CoiHolderSearchResponse,
    CoiOption,
    CoiPolicyContextData,
    CoiPolicySearchItem,
    CoiValidateRequest,
    CoiValidationData,
    CoiValidationResponse,
    CoiVehicleOptionData,
    CoiWorkspaceData,
    CoiWorkspaceResponse,
)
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


def _insured_overrides(body: CoiComposeRefreshRequest | CoiValidateRequest) -> dict[str, str]:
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


def _holder_overrides(body: CoiComposeRefreshRequest | CoiValidateRequest) -> dict[str, str]:
    raw = {
        "name": body.holder_name,
        "address": body.holder_address,
        "city": body.holder_city,
        "state": body.holder_state,
        "zip": body.holder_zip,
        "email": body.holder_email,
    }
    return {key: value.strip() for key, value in raw.items() if value.strip()}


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
