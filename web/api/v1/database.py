"""Capability-protected reads for the React Database workspace."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Query, Request

from core.application.authorization import Capability
from core.application.context import RequestContext
from core.application.dto.customers import CustomerSearchQuery
from core.application.dto.policies import PolicySearchQuery
from core.application.dto.reports import ExpiringPoliciesReportRequest
from core.application.errors import (
    ApplicationValidationError,
    ConflictError,
    FieldError,
    ResourceNotFoundError,
)
from core.application.mutation_receipts import MutationReceiptService, request_fingerprint
from core.application.policy_collection_edits import (
    coverage_edit_blocker,
    coverage_code_options,
    eligible_coverage_vins,
    parse_coverage_rows,
    parse_driver_rows,
    parse_interest_rows,
    parse_vehicle_rows,
    interest_type_options,
)
from core.application.policy_edits import validate_policy_scalar_update
from web.api.v1.schemas.database import (
    CoverageCollectionMutationRequest,
    CustomerDetailData,
    CustomerDetailResponse,
    CustomerEntityMutationRequest,
    CustomerListData,
    CustomerListItem,
    CustomerListResponse,
    CustomerMutationData,
    CustomerMutationResponse,
    CustomerNameMutationRequest,
    DatabaseReportsData,
    DatabaseReportsResponse,
    DatabaseEditorOptionsData,
    DatabaseEditorOptionsResponse,
    DriverCollectionMutationRequest,
    HistoryChangeItem,
    HistoryEntryItem,
    InterestCollectionMutationRequest,
    EditorOptionItem,
    PolicyDeleteData,
    PolicyDeleteRequest,
    PolicyDeleteResponse,
    PolicyDeletionImpactData,
    PolicyDeletionImpactResponse,
    PolicyDetailData,
    PolicyDetailResponse,
    PolicyHistoryData,
    PolicyHistoryResponse,
    PolicyListData,
    PolicyListItem,
    PolicyListResponse,
    PolicyMutationData,
    PolicyMutationResponse,
    PolicyScalarMutationRequest,
    ReportEstimateItem,
    VehicleCollectionMutationRequest,
)
from web.security.authorization import require_http_capability

router = APIRouter(prefix="/database", tags=["api-v1-database"])


def _actor_user_id(context: RequestContext) -> int:
    if context.user_id is None:
        raise ResourceNotFoundError("The authenticated user no longer exists.")
    return int(context.user_id)


def _detail_response(detail, *, message: str, replayed: bool) -> PolicyMutationResponse:
    return PolicyMutationResponse(
        data=PolicyMutationData(
            policy=PolicyDetailData.model_validate(detail, from_attributes=True),
            message=message,
            replayed=replayed,
        )
    )


def _collection_pairs(prefix: str, rows: list[dict]) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for index, row in enumerate(rows):
        for field, value in row.items():
            if isinstance(value, bool):
                rendered = "1" if value else ""
            else:
                rendered = str(value or "")
            pairs.append((f"{prefix}.{index}.{field}", rendered))
    return pairs


def _validated_collection(parsed, *, field: str) -> list[dict]:
    errors = [
        FieldError(f"{field}.{index}.{name}", message)
        for index, row_errors in parsed.errors.items()
        for name, message in row_errors.items()
    ]
    if parsed.collection_error:
        errors.append(FieldError(field, parsed.collection_error))
    if errors:
        raise ApplicationValidationError(
            f"Correct the {field.replace('_', ' ')} fields before saving.",
            field_errors=errors,
        )
    return parsed.normalized


@router.get("/editor-options", response_model=DatabaseEditorOptionsResponse)
def get_database_editor_options(
    _context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
) -> DatabaseEditorOptionsResponse:
    return DatabaseEditorOptionsResponse(data=DatabaseEditorOptionsData(
        coverage_codes=[EditorOptionItem(value=value, label=label) for value, label in coverage_code_options()],
        interest_types=list(interest_type_options()),
    ))


@router.get("/policies", response_model=PolicyListResponse)
def list_policies(
    request: Request,
    query: str = Query(default="", max_length=200),
    status: str = Query(default="", max_length=32),
    sort: str = Query(default="updated_desc", max_length=40),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    _context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
) -> PolicyListResponse:
    try:
        search = PolicySearchQuery(query=query, status=status, sort=sort, page=page, page_size=page_size)
    except ValueError as exc:
        raise ApplicationValidationError(
            "The policy search options are invalid.",
            field_errors=(FieldError("filters", str(exc)),),
        ) from exc
    with request.app.state.runtime.unit_of_work() as uow:
        result = request.app.state.runtime.portfolio(uow.session).list_policy_summaries(search)
    return PolicyListResponse(data=PolicyListData(
        query=search.query, status=search.status, sort=search.sort,
        page=result.page, page_size=result.page_size, total_items=result.total_items,
        total_pages=result.total_pages, has_previous=result.has_previous, has_next=result.has_next,
        items=[PolicyListItem.model_validate(item, from_attributes=True) for item in result.items],
    ))


@router.get("/policies/{policy_id}", response_model=PolicyDetailResponse)
def get_policy(
    policy_id: int,
    request: Request,
    _context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
) -> PolicyDetailResponse:
    with request.app.state.runtime.unit_of_work() as uow:
        detail = request.app.state.runtime.portfolio(uow.session).get_policy_detail_dto(policy_id)
    if detail is None:
        raise ResourceNotFoundError("The requested policy no longer exists.", error_code="policy.not_found")
    return PolicyDetailResponse(data=PolicyDetailData.model_validate(detail, from_attributes=True))


@router.get("/customers", response_model=CustomerListResponse)
def list_customers(
    request: Request,
    query: str = Query(default="", max_length=200),
    filter: str = Query(default="active", max_length=20),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    _context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
) -> CustomerListResponse:
    try:
        search = CustomerSearchQuery(query=query, filter=filter, page=page, page_size=page_size)
    except ValueError as exc:
        raise ApplicationValidationError(
            "The customer search options are invalid.",
            field_errors=(FieldError("filters", str(exc)),),
        ) from exc
    with request.app.state.runtime.unit_of_work() as uow:
        result = request.app.state.runtime.portfolio(uow.session).list_customer_summaries(search)
    return CustomerListResponse(data=CustomerListData(
        query=search.query, filter=search.filter,
        page=result.page, page_size=result.page_size, total_items=result.total_items,
        total_pages=result.total_pages, has_previous=result.has_previous, has_next=result.has_next,
        items=[CustomerListItem.model_validate(item, from_attributes=True) for item in result.items],
    ))


@router.get("/customers/{customer_id}", response_model=CustomerDetailResponse)
def get_customer(
    customer_id: int,
    request: Request,
    _context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
) -> CustomerDetailResponse:
    with request.app.state.runtime.unit_of_work() as uow:
        detail = request.app.state.runtime.portfolio(uow.session).get_customer_detail_dto(customer_id)
    if detail is None:
        raise ResourceNotFoundError("The requested customer no longer exists.", error_code="customer.not_found")
    return CustomerDetailResponse(data=CustomerDetailData.model_validate(detail, from_attributes=True))


@router.get("/reports", response_model=DatabaseReportsResponse)
def get_reports(
    request: Request,
    days: int = Query(default=30),
    query: str = Query(default="", max_length=200),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
) -> DatabaseReportsResponse:
    try:
        report_request = ExpiringPoliciesReportRequest(days=days)
    except ValueError as exc:
        raise ApplicationValidationError(
            "The report options are invalid.",
            field_errors=(FieldError("days", str(exc)),),
        ) from exc
    row_limit = request.app.state.web_settings.report_sync_row_limit
    jobs_enabled = request.app.state.web_settings.report_jobs_enabled
    cleaned_query = query.strip()
    with request.app.state.runtime.unit_of_work() as uow:
        service = request.app.state.runtime.database_reports(uow.session)
        expiring = service.estimate_expiring_policies_report(days=report_request.days, row_limit=row_limit)
        customers = service.estimate_customer_directory_report(row_limit=row_limit)
        policies = service.estimate_full_policy_database_report(row_limit=row_limit)
        search = service.estimate_search_results_report(search_term=cleaned_query, row_limit=row_limit) if cleaned_query else None
    can_export = Capability.DATABASE_EXPORT in context.capabilities

    def estimate_item(key: str, label: str, estimate, downloads: dict[str, str]) -> ReportEstimateItem:
        return ReportEstimateItem(
            key=key, label=label, row_count=estimate.row_count, row_limit=estimate.row_limit,
            within_limit=estimate.within_limit,
            synchronous_downloads=downloads if can_export and estimate.within_limit else {},
            job_creation_href="/database/reports" if can_export and jobs_enabled and not estimate.within_limit else None,
        )

    reports = [
        estimate_item("expiring", f"Expiring policies · {days} days", expiring, {
            "csv": "/database/reports/expiring-policies/csv",
            "xlsx": "/database/reports/expiring-policies/xlsx",
        }),
        estimate_item("customers", "Customer directory", customers, {}),
        estimate_item("policies", "Full policy database", policies, {}),
    ]
    if search is not None:
        reports.append(estimate_item("search", f"Search results · {cleaned_query}", search, {}))
    return DatabaseReportsResponse(data=DatabaseReportsData(
        days=days, query=cleaned_query, jobs_enabled=jobs_enabled, can_export=can_export, reports=reports,
    ))


@router.put("/policies/{policy_id}", response_model=PolicyMutationResponse)
def update_policy_details(
    policy_id: int,
    payload: PolicyScalarMutationRequest,
    request: Request,
    idempotency_key: str = Header(alias="Idempotency-Key"),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
) -> PolicyMutationResponse:
    values, errors = validate_policy_scalar_update(payload.model_dump(exclude={"expected_version"}))
    if payload.expected_version < 1:
        errors["expected_version"] = "The policy version is invalid. Reload and try again."
    if errors:
        raise ApplicationValidationError(
            "Correct the highlighted fields.",
            field_errors=[FieldError(field, message) for field, message in errors.items()],
        )
    fingerprint = request_fingerprint(payload.model_dump())
    with request.app.state.runtime.unit_of_work() as uow:
        receipts = MutationReceiptService(uow.session, actor_user_id=_actor_user_id(context))
        claim = receipts.claim(
            scope=f"policy:{policy_id}:details",
            idempotency_key=idempotency_key,
            fingerprint=fingerprint,
        )
        portfolio = request.app.state.runtime.portfolio(uow.session)
        if claim.replayed:
            detail = portfolio.get_policy_detail_dto(policy_id)
            if detail is None:
                raise ResourceNotFoundError("The requested policy no longer exists.", error_code="policy.not_found")
            return _detail_response(
                detail,
                message=str(claim.receipt.result_json.get("message") or "Policy details updated."),
                replayed=True,
            )
        policy = portfolio.get_policy(policy_id)
        if policy is None:
            raise ResourceNotFoundError("The requested policy no longer exists.", error_code="policy.not_found")
        success, message = request.app.state.runtime.policy_persistence(
            uow.session, actor=context.actor
        ).update_policy(policy, values, expected_version=payload.expected_version, commit=False)
        if not success:
            raise ApplicationValidationError(message)
        detail = portfolio.get_policy_detail_dto(policy_id)
        receipts.complete(claim.receipt, {"resource_id": policy_id, "message": message})
        uow.commit()
    return _detail_response(detail, message=message, replayed=False)


def _update_policy_collection(
    *,
    policy_id: int,
    payload,
    request: Request,
    idempotency_key: str,
    context: RequestContext,
    section: str,
) -> PolicyMutationResponse:
    if payload.expected_version < 1:
        raise ApplicationValidationError(
            "The policy version is invalid.",
            field_errors=(FieldError("expected_version", "Reload and try again."),),
        )
    rows = [item.model_dump() for item in payload.items]
    with request.app.state.runtime.unit_of_work() as read_uow:
        current = request.app.state.runtime.portfolio(read_uow.session).get_policy_detail_dto(policy_id)
    if current is None:
        raise ResourceNotFoundError("The requested policy no longer exists.", error_code="policy.not_found")
    if section == "vehicles":
        normalized = _validated_collection(parse_vehicle_rows(_collection_pairs("vehicles", rows)), field=section)
    elif section == "drivers":
        normalized = _validated_collection(parse_driver_rows(_collection_pairs("drivers", rows)), field=section)
    elif section == "coverages":
        blocker = coverage_edit_blocker(
            coverages=current.coverages,
            vehicle_vins=(vehicle.vin for vehicle in current.vehicles),
        )
        if blocker:
            raise ApplicationValidationError(blocker, field_errors=(FieldError(section, blocker),))
        normalized = _validated_collection(
            parse_coverage_rows(
                _collection_pairs("coverages", rows),
                eligible_vins=eligible_coverage_vins(vehicle.vin for vehicle in current.vehicles),
            ),
            field=section,
        )
    else:
        normalized = _validated_collection(parse_interest_rows(_collection_pairs("interests", rows)), field=section)

    fingerprint = request_fingerprint(payload.model_dump())
    with request.app.state.runtime.unit_of_work() as uow:
        receipts = MutationReceiptService(uow.session, actor_user_id=_actor_user_id(context))
        claim = receipts.claim(
            scope=f"policy:{policy_id}:{section}",
            idempotency_key=idempotency_key,
            fingerprint=fingerprint,
        )
        portfolio = request.app.state.runtime.portfolio(uow.session)
        if claim.replayed:
            detail = portfolio.get_policy_detail_dto(policy_id)
            if detail is None:
                raise ResourceNotFoundError("The requested policy no longer exists.", error_code="policy.not_found")
            return _detail_response(
                detail,
                message=str(claim.receipt.result_json.get("message") or "Policy updated."),
                replayed=True,
            )
        policy = portfolio.get_policy(policy_id)
        if policy is None:
            raise ResourceNotFoundError("The requested policy no longer exists.", error_code="policy.not_found")
        persistence = request.app.state.runtime.policy_persistence(uow.session, actor=context.actor)
        update = {
            "vehicles": persistence.update_vehicle_collection,
            "drivers": persistence.update_driver_collection,
            "coverages": persistence.update_coverage_collection,
            "interests": persistence.update_additional_interest_collection,
        }[section]
        success, message = update(
            policy,
            normalized,
            expected_version=payload.expected_version,
            commit=False,
        )
        if not success:
            raise ApplicationValidationError(message)
        detail = portfolio.get_policy_detail_dto(policy_id)
        receipts.complete(claim.receipt, {"resource_id": policy_id, "message": message})
        uow.commit()
    return _detail_response(detail, message=message, replayed=False)


@router.put("/policies/{policy_id}/vehicles", response_model=PolicyMutationResponse)
def update_policy_vehicles(
    policy_id: int,
    payload: VehicleCollectionMutationRequest,
    request: Request,
    idempotency_key: str = Header(alias="Idempotency-Key"),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
) -> PolicyMutationResponse:
    return _update_policy_collection(
        policy_id=policy_id, payload=payload, request=request, idempotency_key=idempotency_key,
        context=context, section="vehicles",
    )


@router.put("/policies/{policy_id}/drivers", response_model=PolicyMutationResponse)
def update_policy_drivers(
    policy_id: int,
    payload: DriverCollectionMutationRequest,
    request: Request,
    idempotency_key: str = Header(alias="Idempotency-Key"),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
) -> PolicyMutationResponse:
    return _update_policy_collection(
        policy_id=policy_id, payload=payload, request=request, idempotency_key=idempotency_key,
        context=context, section="drivers",
    )


@router.put("/policies/{policy_id}/coverages", response_model=PolicyMutationResponse)
def update_policy_coverages(
    policy_id: int,
    payload: CoverageCollectionMutationRequest,
    request: Request,
    idempotency_key: str = Header(alias="Idempotency-Key"),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
) -> PolicyMutationResponse:
    return _update_policy_collection(
        policy_id=policy_id, payload=payload, request=request, idempotency_key=idempotency_key,
        context=context, section="coverages",
    )


@router.put("/policies/{policy_id}/interests", response_model=PolicyMutationResponse)
def update_policy_interests(
    policy_id: int,
    payload: InterestCollectionMutationRequest,
    request: Request,
    idempotency_key: str = Header(alias="Idempotency-Key"),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
) -> PolicyMutationResponse:
    return _update_policy_collection(
        policy_id=policy_id, payload=payload, request=request, idempotency_key=idempotency_key,
        context=context, section="interests",
    )


@router.get("/policies/{policy_id}/history", response_model=PolicyHistoryResponse)
def get_policy_history(
    policy_id: int,
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    _context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
) -> PolicyHistoryResponse:
    with request.app.state.runtime.unit_of_work() as uow:
        result = request.app.state.runtime.portfolio(uow.session).list_policy_history(
            policy_id, page=page, page_size=page_size
        )
    if result is None:
        raise ResourceNotFoundError("The requested policy no longer exists.", error_code="policy.not_found")
    return PolicyHistoryResponse(data=PolicyHistoryData(
        policy_id=policy_id,
        page=result.page,
        page_size=result.page_size,
        total_items=result.total_items,
        total_pages=result.total_pages,
        has_previous=result.has_previous,
        has_next=result.has_next,
        items=[HistoryEntryItem(
            id=item.id,
            timestamp=item.timestamp,
            source=item.source,
            event_type=item.event_type,
            policy_version=item.policy_version,
            display_kind=item.display_kind,
            changes=[HistoryChangeItem.model_validate(change, from_attributes=True) for change in item.changes],
        ) for item in result.items],
    ))


@router.get("/policies/{policy_id}/deletion-impact", response_model=PolicyDeletionImpactResponse)
def get_policy_deletion_impact(
    policy_id: int,
    request: Request,
    _context: RequestContext = Depends(require_http_capability(Capability.POLICY_DELETE)),
) -> PolicyDeletionImpactResponse:
    with request.app.state.runtime.unit_of_work() as uow:
        impact = request.app.state.runtime.portfolio(uow.session).get_policy_deletion_impact(policy_id)
    if impact is None:
        raise ResourceNotFoundError("The requested policy no longer exists.", error_code="policy.not_found")
    return PolicyDeletionImpactResponse(
        data=PolicyDeletionImpactData.model_validate(impact, from_attributes=True)
    )


@router.delete("/policies/{policy_id}", response_model=PolicyDeleteResponse)
def delete_policy(
    policy_id: int,
    payload: PolicyDeleteRequest,
    request: Request,
    idempotency_key: str = Header(alias="Idempotency-Key"),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_DELETE)),
) -> PolicyDeleteResponse:
    fingerprint = request_fingerprint(payload.model_dump())
    with request.app.state.runtime.unit_of_work() as uow:
        receipts = MutationReceiptService(uow.session, actor_user_id=_actor_user_id(context))
        claim = receipts.claim(
            scope=f"policy:{policy_id}:delete",
            idempotency_key=idempotency_key,
            fingerprint=fingerprint,
        )
        if claim.replayed:
            result = claim.receipt.result_json
            return PolicyDeleteResponse(data=PolicyDeleteData(
                policy_id=policy_id,
                customer_cleanup=str(result.get("customer_cleanup") or "none"),
                replayed=True,
            ))
        portfolio = request.app.state.runtime.portfolio(uow.session, actor=context.actor)
        impact = portfolio.get_policy_deletion_impact(policy_id)
        if impact is None:
            raise ResourceNotFoundError("The requested policy no longer exists.", error_code="policy.not_found")
        if payload.expected_version < 1 or payload.expected_version != impact.version:
            raise ConflictError("This policy changed after deletion was opened.", error_code="resource.stale_version")
        if payload.confirmation.strip() != impact.policy_number:
            raise ApplicationValidationError(
                "Type the policy number exactly as shown.",
                field_errors=(FieldError("confirmation", "The confirmation does not match."),),
            )
        if impact.inbound_replacements:
            raise ConflictError("Deletion is blocked by an inbound replacement-policy reference.")
        result = portfolio.delete_policy_by_id(
            policy_id, expected_version=payload.expected_version, commit=False
        )
        if result is None:
            raise ResourceNotFoundError("The requested policy no longer exists.", error_code="policy.not_found")
        cleanup_result = result.get("customer_cleanup", {})
        cleanup = "removed" if cleanup_result.get("deleted") else (
            "retained" if cleanup_result.get("reason") in {"has_policies", "manual_or_contact_data"} else "none"
        )
        receipts.complete(claim.receipt, {"resource_id": policy_id, "customer_cleanup": cleanup})
        uow.commit()
    return PolicyDeleteResponse(data=PolicyDeleteData(
        policy_id=policy_id, customer_cleanup=cleanup, replayed=False
    ))


def _customer_mutation_response(detail, *, message: str, replayed: bool) -> CustomerMutationResponse:
    return CustomerMutationResponse(data=CustomerMutationData(
        customer=CustomerDetailData.model_validate(detail, from_attributes=True),
        message=message,
        replayed=replayed,
    ))


def _mutate_customer(
    *, customer_id: int, payload, request: Request, idempotency_key: str,
    context: RequestContext, action: str,
) -> CustomerMutationResponse:
    if payload.expected_version < 1:
        raise ApplicationValidationError(
            "The customer version is invalid.",
            field_errors=(FieldError("expected_version", "Reload and try again."),),
        )
    fingerprint = request_fingerprint(payload.model_dump())
    with request.app.state.runtime.unit_of_work() as uow:
        receipts = MutationReceiptService(uow.session, actor_user_id=_actor_user_id(context))
        claim = receipts.claim(
            scope=f"customer:{customer_id}:{action}",
            idempotency_key=idempotency_key,
            fingerprint=fingerprint,
        )
        portfolio = request.app.state.runtime.portfolio(uow.session)
        if claim.replayed:
            detail = portfolio.get_customer_detail_dto(customer_id)
            if detail is None:
                raise ResourceNotFoundError("The requested customer no longer exists.", error_code="customer.not_found")
            return _customer_mutation_response(
                detail,
                message=str(claim.receipt.result_json.get("message") or "Customer updated."),
                replayed=True,
            )
        identity = request.app.state.runtime.identity(uow.session, actor=context.actor)
        if action == "personal-name":
            identity.repair_customer_personal_name(
                customer_id, payload.full_name, payload.expected_version
            )
            message = "Personal name updated."
        else:
            identity.add_customer_alternate_entity(
                customer_id, payload.entity_name, payload.entity_type, payload.expected_version
            )
            message = "Alternate entity added."
        detail = portfolio.get_customer_detail_dto(customer_id)
        if detail is None:
            raise ResourceNotFoundError("The requested customer no longer exists.", error_code="customer.not_found")
        receipts.complete(claim.receipt, {"resource_id": customer_id, "message": message})
        uow.commit()
    return _customer_mutation_response(detail, message=message, replayed=False)


@router.post("/customers/{customer_id}/personal-name", response_model=CustomerMutationResponse)
def update_customer_personal_name(
    customer_id: int,
    payload: CustomerNameMutationRequest,
    request: Request,
    idempotency_key: str = Header(alias="Idempotency-Key"),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
) -> CustomerMutationResponse:
    return _mutate_customer(
        customer_id=customer_id, payload=payload, request=request,
        idempotency_key=idempotency_key, context=context, action="personal-name",
    )


@router.post("/customers/{customer_id}/entities", response_model=CustomerMutationResponse)
def add_customer_entity(
    customer_id: int,
    payload: CustomerEntityMutationRequest,
    request: Request,
    idempotency_key: str = Header(alias="Idempotency-Key"),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
) -> CustomerMutationResponse:
    return _mutate_customer(
        customer_id=customer_id, payload=payload, request=request,
        idempotency_key=idempotency_key, context=context, action="entity",
    )
