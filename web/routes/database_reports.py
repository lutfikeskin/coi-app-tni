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
from core.application.dto.reports import ExpiringPoliciesReportRequest
from core.application.errors import (
    ApplicationValidationError,
    FieldError,
    PayloadTooLargeError,
    ResourceNotFoundError,
)
from web.presenters.database import present_database_report_estimate
from web.routes.shell import build_shell_context
from web.security.authorization import require_http_capability

router = APIRouter(tags=["policy-database"])
templates = Jinja2Templates(directory="web/templates")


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
