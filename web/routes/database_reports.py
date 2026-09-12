"""Bounded Database Reports and durable report-job HTTP adapters."""

from __future__ import annotations

from datetime import datetime
import hashlib
from uuid import uuid4

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from core.application.authorization import Capability, require_capability
from core.application.context import RequestContext
from core.application.dto.reports import (
    AdditionalInterestsReportRequest,
    ExpiringPoliciesReportRequest,
)
from core.application.errors import (
    ApplicationValidationError,
    FieldError,
    PayloadTooLargeError,
    ResourceNotFoundError,
)
from core.application.report_jobs import JOB_TYPE_LABELS
from web.presenters.database import (
    present_additional_interests_report_estimate,
    present_customer_directory_report_estimate,
    present_database_report_estimate,
    present_full_policy_database_report_estimate,
    present_search_results_report_estimate,
)
from web.routes.shell import build_shell_context
from web.htmx import HTMX_VARY_HEADERS, hx_target_id, wants_partial_page
from web.security.authorization import require_http_capability

router = APIRouter(tags=["policy-database"])
templates = Jinja2Templates(directory="web/templates")


@router.get("/database/reports", response_class=HTMLResponse)
def database_reports(
    request: Request,
    days: int = 30,
    q: str = "",
    interest_name: str = "",
    interest_type: str = "",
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
    jobs_enabled = request.app.state.web_settings.report_jobs_enabled
    search_term = (q or "").strip()
    interest_name_term = (interest_name or "").strip()
    interest_type_term = (interest_type or "").strip()
    search_estimate = None
    with request.app.state.runtime.unit_of_work() as uow:
        reports = request.app.state.runtime.database_reports(uow.session)
        estimate = reports.estimate_expiring_policies_report(
            days=report_request.days,
            row_limit=row_limit,
        )
        customer_estimate = reports.estimate_customer_directory_report(row_limit=row_limit)
        full_db_estimate = reports.estimate_full_policy_database_report(row_limit=row_limit)
        additional_interest_estimate = reports.estimate_additional_interests_report(
            name=interest_name_term or None,
            interest_type=interest_type_term or None,
            row_limit=row_limit,
        )
        if search_term:
            try:
                search_estimate = reports.estimate_search_results_report(
                    search_term=search_term,
                    row_limit=row_limit,
                )
            except ValueError:
                search_term = ""
                search_estimate = None
    view = present_database_report_estimate(estimate)
    customer_view = present_customer_directory_report_estimate(
        customer_estimate,
        report_jobs_enabled=jobs_enabled,
    )
    full_db_view = present_full_policy_database_report_estimate(
        full_db_estimate,
        report_jobs_enabled=jobs_enabled,
    )
    search_view = present_search_results_report_estimate(
        search_estimate,
        search_term=search_term,
        row_limit=row_limit,
        report_jobs_enabled=jobs_enabled,
    )
    additional_interest_view = present_additional_interests_report_estimate(
        additional_interest_estimate,
    )
    response_headers = {"Vary": HTMX_VARY_HEADERS}
    if wants_partial_page(request):
        target = hx_target_id(request)
        if target == "database-page-content":
            return templates.TemplateResponse(
                request=request,
                name="fragments/database_tab_response.html",
                context={
                    "database_content_template": "fragments/database_reports_content.html",
                    "database_tab_oob": True,
                    "database_tab_target": True,
                    "active_database_tab": "reports",
                    "report": view,
                    "customer_directory_report": customer_view,
                    "full_policy_database_report": full_db_view,
                    "search_results_report": search_view,
                    "additional_interests_report": additional_interest_view,
                    "report_error": report_error,
                    "report_window_options": (30, 60, 90),
                    "report_jobs_enabled": jobs_enabled,
                    "report_job_idempotency_key": str(uuid4()),
                    "customer_directory_job_idempotency_key": str(uuid4()),
                    "full_policy_database_job_idempotency_key": str(uuid4()),
                    "search_results_job_idempotency_key": str(uuid4()),
                    "csrf_token": request.state.web_session.csrf_token,
                },
                status_code=status_code,
                headers=response_headers,
            )
        if target == "additional-interest-report-estimate":
            return templates.TemplateResponse(
                request=request,
                name="fragments/database_additional_interests_estimate.html",
                context={
                    "additional_interests_report": additional_interest_view,
                    "csrf_token": request.state.web_session.csrf_token,
                    "report": view,
                    "search_results_report": search_view,
                },
                status_code=status_code,
                headers=response_headers,
            )
        return templates.TemplateResponse(
            request=request,
            name="fragments/database_report_estimate.html",
            context={
                "report": view,
                "report_error": report_error,
                "csrf_token": request.state.web_session.csrf_token,
                "report_jobs_enabled": jobs_enabled,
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
            "database_tab_target": True,
            "report": view,
            "customer_directory_report": customer_view,
            "full_policy_database_report": full_db_view,
            "search_results_report": search_view,
            "additional_interests_report": additional_interest_view,
            "report_error": report_error,
            "report_window_options": (30, 60, 90),
            "report_jobs_enabled": jobs_enabled,
            "report_job_idempotency_key": str(uuid4()),
            "customer_directory_job_idempotency_key": str(uuid4()),
            "full_policy_database_job_idempotency_key": str(uuid4()),
            "search_results_job_idempotency_key": str(uuid4()),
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


@router.post("/database/reports/additional-interests/{report_format}")
def download_additional_interests_report(
    report_format: str,
    request: Request,
    interest_name: str = Form(""),
    interest_type: str = Form(""),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
):
    require_capability(context, Capability.DATABASE_EXPORT)
    try:
        report_request = AdditionalInterestsReportRequest(
            name=interest_name,
            interest_type=interest_type,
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
        estimate = report_service.estimate_additional_interests_report(
            name=report_request.name or None,
            interest_type=report_request.interest_type or None,
            row_limit=row_limit,
        )
        if estimate.row_count > row_limit:
            raise PayloadTooLargeError(
                "This report exceeds the synchronous generation limit.",
                field_errors=(
                    FieldError(
                        "report",
                        f"{estimate.row_count} rows exceeds the limit of {row_limit}.",
                        code="too_large",
                    ),
                ),
            )
        report_file = report_service.build_additional_interests_file(report_request)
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
            additional_interest_count=report_file.policy_count,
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
    if not request.app.state.web_settings.report_jobs_enabled:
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
    request.app.state.runtime.dispatch_job(job_uuid)
    return RedirectResponse(f"/database/report-jobs/{job_uuid}", status_code=303)


@router.post("/database/reports/customer-directory/{report_format}/jobs")
def create_customer_directory_report_job(
    report_format: str,
    request: Request,
    idempotency_key: str = Form(...),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
):
    require_capability(context, Capability.DATABASE_EXPORT)
    if not request.app.state.web_settings.report_jobs_enabled:
        raise ResourceNotFoundError("Background report generation is not enabled.")
    with request.app.state.runtime.unit_of_work() as uow:
        created = request.app.state.runtime.report_jobs(
            uow.session, actor=context.actor
        ).create_customer_directory_job(
            report_format=report_format,
            idempotency_key=idempotency_key,
        )
        uow.commit()
    job_uuid = str(created.snapshot.job_id)
    request.app.state.runtime.dispatch_job(job_uuid)
    return RedirectResponse(f"/database/report-jobs/{job_uuid}", status_code=303)


@router.post("/database/reports/full-policy-database/{report_format}/jobs")
def create_full_policy_database_report_job(
    report_format: str,
    request: Request,
    idempotency_key: str = Form(...),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
):
    require_capability(context, Capability.DATABASE_EXPORT)
    if not request.app.state.web_settings.report_jobs_enabled:
        raise ResourceNotFoundError("Background report generation is not enabled.")
    with request.app.state.runtime.unit_of_work() as uow:
        created = request.app.state.runtime.report_jobs(
            uow.session, actor=context.actor
        ).create_full_policy_database_job(
            report_format=report_format,
            idempotency_key=idempotency_key,
        )
        uow.commit()
    job_uuid = str(created.snapshot.job_id)
    request.app.state.runtime.dispatch_job(job_uuid)
    return RedirectResponse(f"/database/report-jobs/{job_uuid}", status_code=303)


@router.post("/database/reports/search-results/{report_format}/jobs")
def create_search_results_report_job(
    report_format: str,
    request: Request,
    search_term: str = Form(...),
    idempotency_key: str = Form(...),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
):
    require_capability(context, Capability.DATABASE_EXPORT)
    if not request.app.state.web_settings.report_jobs_enabled:
        raise ResourceNotFoundError("Background report generation is not enabled.")
    try:
        created = None
        with request.app.state.runtime.unit_of_work() as uow:
            created = request.app.state.runtime.report_jobs(
                uow.session, actor=context.actor
            ).create_search_results_job(
                search_term=search_term,
                report_format=report_format,
                idempotency_key=idempotency_key,
            )
            uow.commit()
    except ValueError as exc:
        raise ApplicationValidationError(
            "The search results report options are invalid.",
            field_errors=(FieldError("search_term", str(exc)),),
        ) from exc
    job_uuid = str(created.snapshot.job_id)
    request.app.state.runtime.dispatch_job(job_uuid)
    return RedirectResponse(f"/database/report-jobs/{job_uuid}", status_code=303)


def _report_job_template_context(request: Request, detail) -> dict[str, object]:
    artifact = detail.artifact
    status = detail.snapshot.status.value
    can_cancel = status in {"queued", "running"}
    can_retry = status in {"failed", "cancelled"} and not (
        artifact is not None and artifact.status.value == "ready"
    )
    return {
        "job": detail.snapshot,
        "job_type_label": JOB_TYPE_LABELS.get(detail.snapshot.job_type, "Tracked report"),
        "artifact": artifact,
        "artifact_expired": bool(artifact and artifact.is_expired(datetime.utcnow())),
        "job_download_href": (
            f"/database/report-jobs/{detail.snapshot.job_id}/artifact" if artifact else None
        ),
        "csrf_token": request.state.web_session.csrf_token,
        "can_cancel": can_cancel,
        "can_retry": can_retry,
        "cancel_href": f"/database/report-jobs/{detail.snapshot.job_id}/cancel",
        "retry_href": f"/database/report-jobs/{detail.snapshot.job_id}/retry",
    }


def _report_job_status_response(request: Request, detail):
    context = _report_job_template_context(request, detail)
    if request.headers.get("HX-Request", "").lower() == "true":
        return templates.TemplateResponse(
            request=request,
            name="fragments/database_report_job_status.html",
            context=context,
            headers={"Vary": "HX-Request"},
        )
    return RedirectResponse(
        f"/database/report-jobs/{detail.snapshot.job_id}",
        status_code=303,
    )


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


@router.post("/database/report-jobs/{job_uuid}/cancel")
def cancel_report_job(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.DATABASE_EXPORT)),
):
    with request.app.state.runtime.unit_of_work() as uow:
        service = request.app.state.runtime.report_jobs(uow.session, actor=context.actor)
        service.request_cancel(job_uuid)
        detail = service.detail(job_uuid)
        uow.commit()
    if detail is None:
        raise ResourceNotFoundError("Report job was not found.")
    return _report_job_status_response(request, detail)


@router.post("/database/report-jobs/{job_uuid}/retry")
def retry_report_job(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.DATABASE_EXPORT)),
):
    if not request.app.state.web_settings.report_jobs_enabled:
        raise ResourceNotFoundError("Background report generation is not enabled.")
    with request.app.state.runtime.unit_of_work() as uow:
        created = request.app.state.runtime.report_jobs(
            uow.session, actor=context.actor
        ).retry_failed_job(job_uuid)
        uow.commit()
    new_job_uuid = str(created.snapshot.job_id)
    request.app.state.runtime.dispatch_job(new_job_uuid)
    if request.headers.get("HX-Request", "").lower() == "true":
        return RedirectResponse(f"/database/report-jobs/{new_job_uuid}", status_code=303)
    return RedirectResponse(f"/database/report-jobs/{new_job_uuid}", status_code=303)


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
