"""Read-only, server-paginated policy database workspace."""

from __future__ import annotations

from datetime import date, datetime
import hashlib
from uuid import uuid4
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from core.application.authorization import Capability, require_capability
from core.application.context import RequestContext
from core.application.dto.customers import CustomerSearchQuery
from core.application.dto.policies import PolicySearchQuery
from core.application.dto.reports import ExpiringPoliciesReportRequest
from core.coverage_normalization import coerce_limit_int, is_slash_limit_value
from core.coverage_ontology import COVERAGE_REGISTRY, validate_coverage

from core.application.errors import (
    ApplicationValidationError,
    FieldError,
    PayloadTooLargeError,
    ResourceNotFoundError,
    StaleVersionError,
)
from web.presenters.database import (
    present_coverage_editor,
    present_customer_detail,
    present_customer_results,
    present_database_report_estimate,
    present_driver_editor,
    present_interest_editor,
    present_policy_delete,
    present_policy_delete_link,
    present_policy_detail,
    present_policy_editor,
    present_policy_history,
    present_policy_results,
    present_vehicle_editor,
)
from web.routes.shell import build_shell_context
from web.security.authorization import require_http_capability
from utils.vehicle_utils import normalize_vin, parse_gvw_pounds, parse_vehicle_year

router = APIRouter(tags=["policy-database"])
templates = Jinja2Templates(directory="web/templates")


@router.get("/database")
def database_root():
    return RedirectResponse("/database/policies", status_code=303)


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
    if request.headers.get("HX-Request", "").lower() == "true":
        return templates.TemplateResponse(
            request=request,
            name="fragments/customer_results.html",
            context={"results": view},
        )
    shell = build_shell_context(request, context)
    shell.update(
        {
            "page_title": "Customers",
            "results": view,
            "active_database_tab": "customers",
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
    try:
        search = CustomerSearchQuery(
            query=query,
            filter=filter,
            page=page,
            page_size=25,
        )
    except ValueError as exc:
        raise ApplicationValidationError(
            "The customer return location is invalid.",
            field_errors=(FieldError("filters", str(exc)),),
        ) from exc
    with request.app.state.runtime.unit_of_work() as uow:
        detail = request.app.state.runtime.portfolio(uow.session).get_customer_detail_dto(customer_id)
    if detail is None:
        raise ResourceNotFoundError(
            "The requested customer no longer exists.",
            error_code="customer.not_found",
        )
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
    shell = build_shell_context(request, context)
    shell.update(
        {
            "page_title": detail.full_name,
            "customer": present_customer_detail(detail, back_href=back_href),
            "active_database_tab": "customers",
        }
    )
    return templates.TemplateResponse(
        request=request,
        name="pages/customer_detail.html",
        context=shell,
    )


@router.get("/database/reports", response_class=HTMLResponse)
def database_reports(
    request: Request,
    days: int = 30,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
):
    report_error = None
    status_code = 200
    try:
        report_request = ExpiringPoliciesReportRequest(days=days)
    except ValueError as exc:
        report_request = ExpiringPoliciesReportRequest()
        report_error = str(exc)
        status_code = 422
    row_limit = request.app.state.web_settings.report_sync_row_limit
    with request.app.state.runtime.unit_of_work() as uow:
        estimate = request.app.state.runtime.database_reports(uow.session).estimate_expiring_policies_report(
            days=report_request.days,
            row_limit=row_limit,
        )
    view = present_database_report_estimate(estimate)
    response_headers = {"Vary": "HX-Request"}
    if request.headers.get("HX-Request", "").lower() == "true":
        return templates.TemplateResponse(
            request=request,
            name="fragments/database_report_estimate.html",
            context={
                "report": view,
                "report_error": report_error,
                "csrf_token": request.state.web_session.csrf_token,
                "report_jobs_enabled": request.app.state.web_settings.report_jobs_inline_enabled,
                "report_job_idempotency_key": str(uuid4()),
            },
            status_code=status_code,
            headers=response_headers,
        )
    shell = build_shell_context(request, context)
    shell.update(
        {
            "page_title": "Database Reports",
            "active_database_tab": "reports",
            "report": view,
            "report_error": report_error,
            "report_window_options": (30, 60, 90),
            "report_jobs_enabled": request.app.state.web_settings.report_jobs_inline_enabled,
            "report_job_idempotency_key": str(uuid4()),
        }
    )
    return templates.TemplateResponse(
        request=request,
        name="pages/database_reports.html",
        context=shell,
        status_code=status_code,
        headers=response_headers,
    )


@router.post("/database/reports/expiring-policies/{report_format}")
def download_expiring_policies_report(
    report_format: str,
    request: Request,
    days: int = Form(30),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
):
    require_capability(context, Capability.DATABASE_EXPORT)
    try:
        report_request = ExpiringPoliciesReportRequest(
            days=days,
            report_format=report_format,
        )
    except ValueError as exc:
        raise ApplicationValidationError(
            "The report download options are invalid.",
            field_errors=(FieldError("report", str(exc)),),
        ) from exc
    row_limit = request.app.state.web_settings.report_sync_row_limit
    byte_limit = request.app.state.web_settings.report_sync_byte_limit
    with request.app.state.runtime.unit_of_work() as uow:
        report_service = request.app.state.runtime.database_reports(uow.session, actor=context.actor)
        prepared = report_service.prepare_expiring_policies_report(days=report_request.days)
    if prepared.row_count > row_limit:
        raise PayloadTooLargeError(
            "This report exceeds the synchronous generation limit.",
            field_errors=(
                FieldError(
                    "report",
                    f"{prepared.row_count} rows exceeds the limit of {row_limit}.",
                    code="too_large",
                ),
            ),
        )
    if prepared.estimated_text_bytes > byte_limit:
        raise PayloadTooLargeError(
            "The report source data exceeds the synchronous payload limit.",
            field_errors=(
                FieldError(
                    "report",
                    f"Report source data exceeds {byte_limit} bytes.",
                    code="too_large",
                ),
            ),
        )
    report_file = report_service.render_expiring_policies_file(prepared, report_request)
    if len(report_file.content) > byte_limit:
        raise PayloadTooLargeError(
            "The generated report exceeds the synchronous payload limit.",
            field_errors=(
                FieldError(
                    "report",
                    f"Generated payload exceeds {byte_limit} bytes.",
                    code="too_large",
                ),
            ),
        )
    with request.app.state.runtime.unit_of_work() as uow:
        request.app.state.runtime.portfolio(uow.session, actor=context.actor).record_database_export(
            scope=report_file.scope,
            report_format="excel" if report_file.report_format == "xlsx" else "csv",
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


@router.post("/database/reports/expiring-policies/{report_format}/jobs")
def create_expiring_policies_report_job(
    report_format: str,
    request: Request,
    days: int = Form(30),
    idempotency_key: str = Form(...),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
):
    require_capability(context, Capability.DATABASE_EXPORT)
    if not request.app.state.web_settings.report_jobs_inline_enabled:
        raise ResourceNotFoundError("Background report generation is not enabled.")
    with request.app.state.runtime.unit_of_work() as uow:
        created = request.app.state.runtime.report_jobs(
            uow.session, actor=context.actor
        ).create_expiring_policies_job(
            days=days,
            report_format=report_format,
            idempotency_key=idempotency_key,
        )
        uow.commit()
    job_uuid = str(created.snapshot.job_id)
    request.app.state.runtime.inline_outbox_drainer().drain_job(job_uuid)
    return RedirectResponse(f"/database/report-jobs/{job_uuid}", status_code=303)


def _report_job_template_context(request: Request, detail) -> dict[str, object]:
    artifact = detail.artifact
    return {
        "job": detail.snapshot,
        "artifact": artifact,
        "artifact_expired": bool(artifact and artifact.is_expired(datetime.utcnow())),
        "job_download_href": (
            f"/database/report-jobs/{detail.snapshot.job_id}/artifact" if artifact else None
        ),
    }


@router.get("/database/report-jobs/{job_uuid}", response_class=HTMLResponse)
def report_job_page(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.DATABASE_EXPORT)),
):
    with request.app.state.runtime.unit_of_work() as uow:
        detail = request.app.state.runtime.report_jobs(
            uow.session, actor=context.actor
        ).detail(job_uuid)
    if detail is None:
        raise ResourceNotFoundError("Report job was not found.")
    shell = build_shell_context(request, context)
    shell.update({"page_title": "Report Job", **_report_job_template_context(request, detail)})
    return templates.TemplateResponse(
        request=request,
        name="pages/database_report_job.html",
        context=shell,
        headers={"Vary": "HX-Request"},
    )


@router.get("/database/report-jobs/{job_uuid}/status", response_class=HTMLResponse)
def report_job_status(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.DATABASE_EXPORT)),
):
    with request.app.state.runtime.unit_of_work() as uow:
        detail = request.app.state.runtime.report_jobs(
            uow.session, actor=context.actor
        ).detail(job_uuid)
    if detail is None:
        raise ResourceNotFoundError("Report job was not found.")
    return templates.TemplateResponse(
        request=request,
        name="fragments/database_report_job_status.html",
        context=_report_job_template_context(request, detail),
        headers={"Vary": "HX-Request"},
    )


@router.get("/database/report-jobs/{job_uuid}/artifact")
def download_report_job_artifact(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.DATABASE_EXPORT)),
):
    with request.app.state.runtime.unit_of_work() as uow:
        service = request.app.state.runtime.report_jobs(uow.session, actor=context.actor)
        artifact = service.artifact_record(job_uuid)
        if artifact is None or artifact.status != "ready":
            raise ResourceNotFoundError("Report artifact was not found.")
        if artifact.expires_at is not None and artifact.expires_at <= datetime.utcnow():
            raise ResourceNotFoundError("Report artifact was not found.")
        storage_key = str(artifact.storage_key)
        filename = str(artifact.filename)
        content_type = str(artifact.content_type)
        expected_size = int(artifact.byte_count)
        expected_sha = str(artifact.sha256)
        artifact_uuid = str(artifact.artifact_uuid)
    content = request.app.state.runtime.artifact_store().get(storage_key)
    if len(content) != expected_size or hashlib.sha256(content).hexdigest() != expected_sha:
        raise ResourceNotFoundError("Report artifact was not found.")
    with request.app.state.runtime.unit_of_work() as uow:
        request.app.state.runtime.audit(uow.session).record(
            "database.report_artifact_downloaded",
            category="database",
            outcome="success",
            actor=context.actor,
            object_type="artifact",
            object_id=artifact_uuid,
            metadata={"job_uuid": job_uuid, "byte_count": len(content)},
            commit=False,
        )
        uow.commit()
    return Response(
        content=content,
        media_type=content_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Length": str(len(content)),
        },
    )


@router.get("/database/policies", response_class=HTMLResponse)
def policy_list(
    request: Request,
    query: str = "",
    status: str = "",
    sort: str = "updated_desc",
    page: int = 1,
    deleted: str = "",
    cleanup: str = "",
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
    list_notice = None
    if deleted:
        cleanup_messages = {
            "removed": " The orphaned extraction-only customer profile was also removed.",
            "retained": " The linked customer profile was retained.",
            "none": "",
        }
        list_notice = f"Policy {deleted} was deleted.{cleanup_messages.get(cleanup, '')}"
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
            "list_notice": list_notice,
            "active_database_tab": "policies",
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
            "delete_view": present_policy_delete_link(policy_id),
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


_VEHICLE_FIELDS = frozenset({"year", "make", "model", "vin", "gvw", "type", "chassis", "body"})


def _parse_vehicle_rows(form) -> tuple[list[dict[str, str]], list[dict], dict[int, dict[str, str]], str | None]:
    grouped: dict[int, dict[str, str]] = {}
    collection_error = None
    for key, value in form.multi_items():
        if not key.startswith("vehicles."):
            continue
        parts = key.split(".")
        if len(parts) != 3 or not parts[1].isdigit() or parts[2] not in _VEHICLE_FIELDS:
            collection_error = "The vehicle form structure is invalid."
            continue
        index = int(parts[1])
        if index > 9999:
            collection_error = "The vehicle row index is invalid."
            continue
        row = grouped.setdefault(index, {})
        if parts[2] in row:
            collection_error = "A vehicle field was submitted more than once."
            continue
        row[parts[2]] = str(value)
    if len(grouped) > 50:
        collection_error = "A policy can contain at most 50 vehicles in this editor."
    drafts: list[dict[str, str]] = []
    normalized: list[dict] = []
    errors: dict[int, dict[str, str]] = {}
    for output_index, source_index in enumerate(sorted(grouped)):
        raw = {field: grouped[source_index].get(field, "").strip() for field in _VEHICLE_FIELDS}
        if not any(raw.values()):
            continue
        drafts.append(raw)
        row_errors: dict[str, str] = {}
        year = parse_vehicle_year(raw["year"])
        if raw["year"] and year is None:
            row_errors["year"] = "Enter a valid model year."
        gvw = parse_gvw_pounds(raw["gvw"])
        if raw["gvw"] and gvw is None:
            row_errors["gvw"] = "Enter a GVW between 500 and 100,000 pounds."
        for field in ("make", "model", "vin", "type", "chassis", "body"):
            if len(raw[field]) > 255:
                row_errors[field] = "Must be 255 characters or fewer."
        vin_text = raw["vin"].upper()
        vin = normalize_vin(vin_text) or (vin_text or None)
        normalized.append(
            {
                "year": year,
                "make": raw["make"] or None,
                "model": raw["model"] or None,
                "vin": vin,
                "gvw": gvw,
                "type": raw["type"] or None,
                "chassis": raw["chassis"] or None,
                "body": raw["body"] or None,
            }
        )
        if row_errors:
            errors[output_index] = row_errors
    return drafts, normalized, errors, collection_error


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
    if request.headers.get("HX-Request", "").lower() == "true":
        return templates.TemplateResponse(
            request=request,
            name="fragments/policy_vehicles_editor.html",
            context=fragment,
            status_code=status_code,
        )
    with request.app.state.runtime.unit_of_work() as uow:
        history_result = request.app.state.runtime.portfolio(uow.session).list_policy_history(
            detail.id,
            page=1,
            page_size=10,
        )
    shell = build_shell_context(request, context)
    shell.update(
        {
            "page_title": f"Edit vehicles · {detail.policy_number}",
            "detail": present_policy_detail(detail),
            "history": present_policy_history(history_result, policy_id=detail.id),
            "vehicle_editor": editor,
            "vehicle_edit_mode": True,
        }
    )
    return templates.TemplateResponse(
        request=request,
        name="pages/policy_detail.html",
        context=shell,
        status_code=status_code,
    )


@router.get("/database/policies/{policy_id}/vehicles/edit", response_class=HTMLResponse)
def policy_vehicles_edit(
    policy_id: int,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    return _render_vehicle_editor(request, context, _load_policy_detail(request, policy_id))


@router.post("/database/policies/{policy_id}/vehicles", response_class=HTMLResponse)
async def policy_vehicles_update(
    policy_id: int,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    form = await request.form()
    detail = _load_policy_detail(request, policy_id)
    drafts, vehicles, errors, collection_error = _parse_vehicle_rows(form)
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
                raise ResourceNotFoundError("The requested policy no longer exists.", error_code="policy.not_found")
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
    if request.headers.get("HX-Request", "").lower() == "true":
        refreshed = _load_policy_detail(request, policy_id)
        return templates.TemplateResponse(
            request=request,
            name="fragments/policy_vehicles_read.html",
            context={"detail": present_policy_detail(refreshed), "vehicle_notice": message},
        )
    return RedirectResponse(f"/database/policies/{policy_id}?saved=1", status_code=303)


_DRIVER_FIELDS = frozenset({"full_name", "license_number", "is_excluded"})


def _parse_driver_rows(form) -> tuple[list[dict[str, str]], list[dict], dict[int, dict[str, str]], str | None]:
    grouped: dict[int, dict[str, str]] = {}
    collection_error = None
    for key, value in form.multi_items():
        if not key.startswith("drivers."):
            continue
        parts = key.split(".")
        if len(parts) != 3 or not parts[1].isdigit() or parts[2] not in _DRIVER_FIELDS:
            collection_error = "The driver form structure is invalid."
            continue
        index = int(parts[1])
        if index > 9999:
            collection_error = "The driver row index is invalid."
            continue
        row = grouped.setdefault(index, {})
        if parts[2] in row:
            collection_error = "A driver field was submitted more than once."
            continue
        row[parts[2]] = str(value)
    if len(grouped) > 50:
        collection_error = "A policy can contain at most 50 drivers in this editor."
    drafts: list[dict[str, str]] = []
    normalized: list[dict] = []
    errors: dict[int, dict[str, str]] = {}
    for output_index, source_index in enumerate(sorted(grouped)):
        source = grouped[source_index]
        raw = {
            "full_name": source.get("full_name", "").strip(),
            "license_number": source.get("license_number", "").strip(),
            "is_excluded": "1" if source.get("is_excluded") in {"1", "true", "on", "yes"} else "",
        }
        if not any(raw.values()):
            continue
        drafts.append(raw)
        row_errors: dict[str, str] = {}
        if not raw["full_name"]:
            row_errors["full_name"] = "Full name is required for a populated driver row."
        if len(raw["full_name"]) > 255:
            row_errors["full_name"] = "Must be 255 characters or fewer."
        if len(raw["license_number"]) > 100:
            row_errors["license_number"] = "Must be 100 characters or fewer."
        normalized.append(
            {
                "full_name": raw["full_name"] or None,
                "license_number": raw["license_number"] or None,
                "is_excluded": bool(raw["is_excluded"]),
            }
        )
        if row_errors:
            errors[output_index] = row_errors
    return drafts, normalized, errors, collection_error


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
    if request.headers.get("HX-Request", "").lower() == "true":
        return templates.TemplateResponse(
            request=request,
            name="fragments/policy_drivers_editor.html",
            context=fragment,
            status_code=status_code,
        )
    with request.app.state.runtime.unit_of_work() as uow:
        history_result = request.app.state.runtime.portfolio(uow.session).list_policy_history(
            detail.id, page=1, page_size=10
        )
    shell = build_shell_context(request, context)
    shell.update(
        {
            "page_title": f"Edit drivers · {detail.policy_number}",
            "detail": present_policy_detail(detail),
            "history": present_policy_history(history_result, policy_id=detail.id),
            "driver_editor": editor,
            "driver_edit_mode": True,
        }
    )
    return templates.TemplateResponse(
        request=request,
        name="pages/policy_detail.html",
        context=shell,
        status_code=status_code,
    )


@router.get("/database/policies/{policy_id}/drivers/edit", response_class=HTMLResponse)
def policy_drivers_edit(
    policy_id: int,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    return _render_driver_editor(request, context, _load_policy_detail(request, policy_id))


@router.post("/database/policies/{policy_id}/drivers", response_class=HTMLResponse)
async def policy_drivers_update(
    policy_id: int,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    form = await request.form()
    detail = _load_policy_detail(request, policy_id)
    drafts, drivers, errors, collection_error = _parse_driver_rows(form)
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
            request, context, detail, rows=drafts, errors=errors,
            collection_error=collection_error,
            message="Correct the driver fields before saving.", status_code=422,
        )
    try:
        with request.app.state.runtime.unit_of_work() as uow:
            policy = request.app.state.runtime.portfolio(uow.session).get_policy(policy_id)
            if policy is None:
                raise ResourceNotFoundError("The requested policy no longer exists.", error_code="policy.not_found")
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
            request, context, current, rows=drafts,
            collection_error="This policy changed after you opened the driver editor.",
            message="Your driver draft was preserved. Review and submit it again.",
            status_code=409,
        )
    if request.headers.get("HX-Request", "").lower() == "true":
        refreshed = _load_policy_detail(request, policy_id)
        return templates.TemplateResponse(
            request=request,
            name="fragments/policy_drivers_read.html",
            context={"detail": present_policy_detail(refreshed), "driver_notice": message},
        )
    return RedirectResponse(f"/database/policies/{policy_id}?saved=1", status_code=303)


_COVERAGE_FIELDS = frozenset({
    "coverage_code", "vehicle_vin", "per_person", "per_accident", "per_occurrence",
    "combined_single_limit", "aggregate", "deductible", "limit_descriptor",
})
_COVERAGE_LIMIT_FIELDS = (
    "per_person", "per_accident", "per_occurrence", "combined_single_limit", "aggregate"
)


def _eligible_coverage_vins(detail) -> set[str]:
    counts: dict[str, int] = {}
    for vehicle in detail.vehicles:
        vin = normalize_vin(vehicle.vin)
        if vin:
            counts[vin] = counts.get(vin, 0) + 1
    return {vin for vin, count in counts.items() if count == 1}


def _coverage_edit_blocker(detail) -> str | None:
    eligible = _eligible_coverage_vins(detail)
    for coverage in detail.coverages:
        if coverage.code not in COVERAGE_REGISTRY:
            return "A legacy coverage uses an unknown ontology code. Normalize it before editing coverages here."
        if coverage.vehicle_vin and normalize_vin(coverage.vehicle_vin) not in eligible:
            return "A vehicle-specific coverage cannot be matched to one canonical VIN. Correct vehicle VINs first."
    return None


def _parse_coverage_rows(form, *, eligible_vins: set[str]):
    grouped: dict[int, dict[str, str]] = {}
    collection_error = None
    for key, value in form.multi_items():
        if not key.startswith("coverages."):
            continue
        parts = key.split(".")
        if len(parts) != 3 or not parts[1].isdigit() or parts[2] not in _COVERAGE_FIELDS:
            collection_error = "The coverage form structure is invalid."
            continue
        index = int(parts[1])
        if index > 9999:
            collection_error = "The coverage row index is invalid."
            continue
        row = grouped.setdefault(index, {})
        if parts[2] in row:
            collection_error = "A coverage field was submitted more than once."
            continue
        row[parts[2]] = str(value)
    if len(grouped) > 50:
        collection_error = "A policy can contain at most 50 coverages in this editor."
    drafts, normalized = [], []
    errors: dict[int, dict[str, str]] = {}
    identities: set[tuple[str, str]] = set()
    for output_index, source_index in enumerate(sorted(grouped)):
        raw = {field: grouped[source_index].get(field, "").strip() for field in _COVERAGE_FIELDS}
        if not any(raw.values()):
            continue
        drafts.append(raw)
        row_errors: dict[str, str] = {}
        code = raw["coverage_code"]
        registry = COVERAGE_REGISTRY.get(code)
        if registry is None:
            row_errors["coverage_code"] = "Select a canonical coverage."
        vehicle_vin = normalize_vin(raw["vehicle_vin"]) if raw["vehicle_vin"] else None
        if raw["vehicle_vin"] and vehicle_vin not in eligible_vins:
            row_errors["vehicle_vin"] = "Select one of this policy's uniquely identified vehicles."
        parsed: dict[str, int | None] = {}
        for field in (*_COVERAGE_LIMIT_FIELDS, "deductible"):
            text = raw[field]
            value = coerce_limit_int(text) if text else None
            if text and (is_slash_limit_value(text) or text.lstrip().startswith("-") or value is None):
                row_errors[field] = "Enter one non-negative monetary amount."
            elif value is not None and value > 2_147_483_647:
                row_errors[field] = "Amount exceeds the supported maximum."
            parsed[field] = value
        if len(raw["limit_descriptor"]) > 255:
            row_errors["limit_descriptor"] = "Must be 255 characters or fewer."
        if registry is not None:
            coverage = {
                "coverage_code": code,
                "type": registry["display_name"],
                "display_name": registry["display_name"],
                "family": registry["family"],
                "limit_structure": registry["limit_structure"],
                "limits": {field: parsed[field] for field in _COVERAGE_LIMIT_FIELDS},
                "deductible": parsed["deductible"],
                "limit_descriptor": raw["limit_descriptor"] or None,
                "vehicle_vin": vehicle_vin,
            }
            valid, validation_message = validate_coverage(coverage)
            if not valid and not row_errors:
                row_errors["coverage_code"] = str(validation_message)
            normalized.append(coverage)
            identity = (code, vehicle_vin or "")
            if identity in identities:
                row_errors["coverage_code"] = "Duplicate coverage for the same vehicle association."
            identities.add(identity)
        else:
            normalized.append({})
        if row_errors:
            errors[output_index] = row_errors
    return drafts, normalized, errors, collection_error


def _render_coverage_editor(
    request: Request, context: RequestContext, detail, *, rows=None, errors=None,
    message=None, collection_error=None, status_code: int = 200,
):
    editor = present_coverage_editor(
        detail, rows=rows, errors=errors, message=message, collection_error=collection_error
    )
    fragment = {"coverage_editor": editor, "csrf_token": request.state.web_session.csrf_token}
    if request.headers.get("HX-Request", "").lower() == "true":
        return templates.TemplateResponse(
            request=request, name="fragments/policy_coverages_editor.html",
            context=fragment, status_code=status_code,
        )
    with request.app.state.runtime.unit_of_work() as uow:
        history_result = request.app.state.runtime.portfolio(uow.session).list_policy_history(
            detail.id, page=1, page_size=10
        )
    shell = build_shell_context(request, context)
    shell.update({
        "page_title": f"Edit coverages · {detail.policy_number}",
        "detail": present_policy_detail(detail),
        "history": present_policy_history(history_result, policy_id=detail.id),
        "coverage_editor": editor,
        "coverage_edit_mode": True,
    })
    return templates.TemplateResponse(
        request=request, name="pages/policy_detail.html", context=shell, status_code=status_code
    )


@router.get("/database/policies/{policy_id}/coverages/edit", response_class=HTMLResponse)
def policy_coverages_edit(
    policy_id: int, request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    detail = _load_policy_detail(request, policy_id)
    return _render_coverage_editor(
        request, context, detail, collection_error=_coverage_edit_blocker(detail)
    )


@router.post("/database/policies/{policy_id}/coverages", response_class=HTMLResponse)
async def policy_coverages_update(
    policy_id: int, request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    form = await request.form()
    detail = _load_policy_detail(request, policy_id)
    blocker = _coverage_edit_blocker(detail)
    drafts, coverages, errors, collection_error = _parse_coverage_rows(
        form, eligible_vins=_eligible_coverage_vins(detail)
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
            request, context, detail, rows=drafts, errors=errors,
            collection_error=collection_error,
            message="Correct the coverage fields before saving.", status_code=422,
        )
    try:
        with request.app.state.runtime.unit_of_work() as uow:
            policy = request.app.state.runtime.portfolio(uow.session).get_policy(policy_id)
            if policy is None:
                raise ResourceNotFoundError("The requested policy no longer exists.", error_code="policy.not_found")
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
            request, context, current, rows=drafts,
            collection_error="This policy changed after you opened the coverage editor.",
            message="Your coverage draft was preserved. Review and submit it again.",
            status_code=409,
        )
    if request.headers.get("HX-Request", "").lower() == "true":
        refreshed = _load_policy_detail(request, policy_id)
        return templates.TemplateResponse(
            request=request, name="fragments/policy_coverages_read.html",
            context={"detail": present_policy_detail(refreshed), "coverage_notice": message},
        )
    return RedirectResponse(f"/database/policies/{policy_id}?saved=1", status_code=303)


_INTEREST_FIELDS = frozenset({"name", "address", "interest_type"})
_INTEREST_TYPES = frozenset({"Certificate Holder", "Additional Insured", "Loss Payee", "Lienholder", "Other"})


def _parse_interest_rows(form):
    grouped: dict[int, dict[str, str]] = {}
    collection_error = None
    for key, value in form.multi_items():
        if not key.startswith("interests."):
            continue
        parts = key.split(".")
        if len(parts) != 3 or not parts[1].isdigit() or parts[2] not in _INTEREST_FIELDS:
            collection_error = "The additional-interest form structure is invalid."
            continue
        index = int(parts[1])
        if index > 9999:
            collection_error = "The additional-interest row index is invalid."
            continue
        row = grouped.setdefault(index, {})
        if parts[2] in row:
            collection_error = "An additional-interest field was submitted more than once."
            continue
        row[parts[2]] = str(value)
    if len(grouped) > 50:
        collection_error = "A policy can contain at most 50 additional interests in this editor."
    drafts, normalized = [], []
    errors: dict[int, dict[str, str]] = {}
    identities: set[tuple[str, str, str]] = set()
    for output_index, source_index in enumerate(sorted(grouped)):
        raw = {field: grouped[source_index].get(field, "").strip() for field in _INTEREST_FIELDS}
        if not any(raw.values()):
            continue
        drafts.append(raw)
        row_errors: dict[str, str] = {}
        if not raw["name"]:
            row_errors["name"] = "Name is required for a populated interest row."
        if len(raw["name"]) > 255:
            row_errors["name"] = "Must be 255 characters or fewer."
        if len(raw["address"]) > 500:
            row_errors["address"] = "Must be 500 characters or fewer."
        if raw["interest_type"] and raw["interest_type"] not in _INTEREST_TYPES:
            row_errors["interest_type"] = "Select a supported interest type."
        identity = (raw["name"].casefold(), raw["interest_type"].casefold(), raw["address"].casefold())
        if identity in identities:
            row_errors["name"] = "Duplicate additional-interest row."
        identities.add(identity)
        normalized.append({
            "name": raw["name"] or None,
            "address": raw["address"] or None,
            "interest_type": raw["interest_type"] or None,
        })
        if row_errors:
            errors[output_index] = row_errors
    return drafts, normalized, errors, collection_error


def _render_interest_editor(
    request: Request, context: RequestContext, detail, *, rows=None, errors=None,
    message=None, collection_error=None, status_code: int = 200,
):
    editor = present_interest_editor(
        detail, rows=rows, errors=errors, message=message, collection_error=collection_error
    )
    fragment = {"interest_editor": editor, "csrf_token": request.state.web_session.csrf_token}
    if request.headers.get("HX-Request", "").lower() == "true":
        return templates.TemplateResponse(
            request=request, name="fragments/policy_interests_editor.html",
            context=fragment, status_code=status_code,
        )
    with request.app.state.runtime.unit_of_work() as uow:
        history_result = request.app.state.runtime.portfolio(uow.session).list_policy_history(
            detail.id, page=1, page_size=10
        )
    shell = build_shell_context(request, context)
    shell.update({
        "page_title": f"Edit interests · {detail.policy_number}",
        "detail": present_policy_detail(detail),
        "history": present_policy_history(history_result, policy_id=detail.id),
        "interest_editor": editor,
        "interest_edit_mode": True,
    })
    return templates.TemplateResponse(
        request=request, name="pages/policy_detail.html", context=shell, status_code=status_code
    )


@router.get("/database/policies/{policy_id}/interests/edit", response_class=HTMLResponse)
def policy_interests_edit(
    policy_id: int, request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    return _render_interest_editor(request, context, _load_policy_detail(request, policy_id))


@router.post("/database/policies/{policy_id}/interests", response_class=HTMLResponse)
async def policy_interests_update(
    policy_id: int, request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    form = await request.form()
    detail = _load_policy_detail(request, policy_id)
    drafts, interests, errors, collection_error = _parse_interest_rows(form)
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
            request, context, detail, rows=drafts, errors=errors,
            collection_error=collection_error,
            message="Correct the additional-interest fields before saving.", status_code=422,
        )
    try:
        with request.app.state.runtime.unit_of_work() as uow:
            policy = request.app.state.runtime.portfolio(uow.session).get_policy(policy_id)
            if policy is None:
                raise ResourceNotFoundError("The requested policy no longer exists.", error_code="policy.not_found")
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
            request, context, current, rows=drafts,
            collection_error="This policy changed after you opened the additional-interest editor.",
            message="Your additional-interest draft was preserved. Review and submit it again.",
            status_code=409,
        )
    if request.headers.get("HX-Request", "").lower() == "true":
        refreshed = _load_policy_detail(request, policy_id)
        return templates.TemplateResponse(
            request=request, name="fragments/policy_interests_read.html",
            context={"detail": present_policy_detail(refreshed), "interest_notice": message},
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
    if request.headers.get("HX-Request", "").lower() == "true":
        return templates.TemplateResponse(
            request=request,
            name="fragments/policy_delete_confirmation.html",
            context={"delete_view": view, "csrf_token": request.state.web_session.csrf_token},
            status_code=status_code,
        )
    shell = build_shell_context(request, context)
    detail = _load_policy_detail(request, impact.policy_id)
    shell.update(
        {
            "page_title": f"Delete {impact.policy_number}",
            "detail": present_policy_detail(detail),
            "delete_view": view,
            "delete_confirm_mode": True,
        }
    )
    return templates.TemplateResponse(
        request=request,
        name="pages/policy_detail.html",
        context=shell,
        status_code=status_code,
    )


@router.get("/database/policies/{policy_id}/delete", response_class=HTMLResponse)
def policy_delete_confirmation(
    policy_id: int,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_DELETE)),
):
    with request.app.state.runtime.unit_of_work() as uow:
        impact = request.app.state.runtime.portfolio(uow.session).get_policy_deletion_impact(policy_id)
    if impact is None:
        raise ResourceNotFoundError("The requested policy no longer exists.", error_code="policy.not_found")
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
        impact = request.app.state.runtime.portfolio(uow.session).get_policy_deletion_impact(policy_id)
    if impact is None:
        raise ResourceNotFoundError("The requested policy no longer exists.", error_code="policy.not_found")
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
            result = request.app.state.runtime.portfolio(uow.session, actor=context.actor).delete_policy_by_id(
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
            current = request.app.state.runtime.portfolio(uow.session).get_policy_deletion_impact(policy_id)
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
            request.app.state.runtime.portfolio(uow.session, actor=context.actor).record_policy_delete_failure(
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
    if request.headers.get("HX-Request", "").lower() == "true":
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
