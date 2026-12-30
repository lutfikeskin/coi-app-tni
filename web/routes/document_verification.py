"""Check a returned PDF against the documents this agency issued (any signed-in user)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool

from core import business_time
from core.application.authorization import Capability
from core.application.context import RequestContext
from core.application.document_verification import (
    DocumentVerificationService,
    VerificationResult,
)
from core.application.errors import ApplicationError, PayloadTooLargeError
from core.application.pdf_upload import (
    DEFAULT_MAX_PDF_BYTES,
    sanitize_pdf_filename,
    validate_pdf_magic_and_type,
)
from web.htmx import HTMX_VARY_HEADERS, wants_fragment_response
from web.routes.shell import build_shell_context
from web.security.authorization import require_http_capability

router = APIRouter(tags=["document-verification"])
templates = Jinja2Templates(directory="web/templates")

VERIFY_PATH = "/documents/verify"
# The page started as admin-only under /admin; keep old bookmarks working.
LEGACY_VERIFY_PATH = "/admin/document-verification"
VERIFY_MAX_BYTES = DEFAULT_MAX_PDF_BYTES


def _page(
    request: Request,
    context: RequestContext,
    *,
    result: VerificationResult | None = None,
    filename: str = "",
    error: str = "",
    preview_id: str | None = None,
    status_code: int = 200,
):
    preview_href = f"{VERIFY_PATH}/preview/{preview_id}" if preview_id else ""
    issued = result.issued if result is not None else None
    issued_label = business_time.format_datetime(issued.prepared_at) if issued else ""
    delivered_label = (
        business_time.format_datetime(issued.last_delivered_at)
        if issued is not None and issued.last_delivered_at is not None
        else ""
    )
    if request.method == "POST" and wants_fragment_response(request):
        return templates.TemplateResponse(
            request=request,
            name="fragments/document_verification_result.html",
            context={
                "result": result,
                "filename": filename,
                "error": error,
                "issued_label": issued_label,
                "delivered_label": delivered_label,
                "preview_href": preview_href,
                "preview_oob": True,
            },
            status_code=status_code,
            headers={"Vary": HTMX_VARY_HEADERS},
        )
    shell = build_shell_context(request, context)
    shell.update(
        {
            "page_title": "Verify Document",
            "result": result,
            "filename": filename,
            "error": error,
            "issued_label": issued_label,
            "delivered_label": delivered_label,
            "preview_href": preview_href,
            "verify_path": VERIFY_PATH,
            "max_mb": VERIFY_MAX_BYTES // (1024 * 1024),
        }
    )
    return templates.TemplateResponse(
        request=request,
        name="pages/document_verification.html",
        context=shell,
        status_code=status_code,
    )


async def _read_pdf(upload: UploadFile) -> bytes:
    content = await upload.read(VERIFY_MAX_BYTES + 1)
    if len(content) > VERIFY_MAX_BYTES:
        raise PayloadTooLargeError(f"PDFs are limited to {VERIFY_MAX_BYTES // (1024 * 1024)} MB.")
    validate_pdf_magic_and_type(head=content[:8], content_type=upload.content_type)
    return content


@router.get(LEGACY_VERIFY_PATH, include_in_schema=False)
def legacy_document_verification_page():
    return RedirectResponse(VERIFY_PATH, status_code=308)


@router.get(VERIFY_PATH, response_class=HTMLResponse)
def document_verification_page(
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.DOCUMENT_VERIFY)),
):
    return _page(request, context)


@router.post(f"{VERIFY_PATH}/lookup", response_class=HTMLResponse)
def lookup_documents(
    request: Request,
    policy_number: str = Form(..., min_length=1, max_length=120),
    context: RequestContext = Depends(require_http_capability(Capability.DOCUMENT_VERIFY)),
):
    with request.app.state.runtime.unit_of_work() as uow:
        matches = _service(request, context, uow.session).lookup_by_policy_number(policy_number)
    return templates.TemplateResponse(
        request=request,
        name="fragments/document_lookup.html",
        context={"matches": matches, "format_date": business_time.format_datetime},
        headers={"Cache-Control": "private, no-store"},
    )


@router.post(VERIFY_PATH, response_class=HTMLResponse)
async def verify_document(
    request: Request,
    file: UploadFile = File(...),
    context: RequestContext = Depends(require_http_capability(Capability.DOCUMENT_VERIFY)),
):
    """Check one uploaded PDF and keep it briefly for the browser's PDF viewer."""
    filename = (file.filename or "").replace("\\", "/").split("/")[-1][:180]
    try:
        content = await _read_pdf(file)
        # Parsing an uploaded PDF is slow, blocking work; keep it off the event
        # loop so one file cannot stall every other request on this worker.
        result, preview_id = await run_in_threadpool(
            _verify_and_keep, request, context, content, sanitize_pdf_filename(filename)
        )
    except ApplicationError as exc:
        return _page(request, context, filename=filename, error=str(exc.detail), status_code=422)
    return _page(request, context, result=result, filename=filename, preview_id=preview_id)


def _verify_and_keep(
    request: Request, context: RequestContext, content: bytes, filename: str
) -> tuple[VerificationResult, str | None]:
    with request.app.state.runtime.unit_of_work() as uow:
        service = _service(request, context, uow.session)
        result = service.verify(content)
        preview_id = service.store_preview(content, filename)
        uow.commit()
    return result, preview_id


@router.get(VERIFY_PATH + "/preview/{preview_id}")
def verify_document_preview(
    preview_id: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.DOCUMENT_VERIFY)),
):
    """Serve the checked file inline to the admin who uploaded it, while it lasts."""
    with request.app.state.runtime.unit_of_work() as uow:
        content, filename = _service(request, context, uow.session).load_preview(preview_id)
    safe_name = filename.replace('"', "")
    return Response(
        content=content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="{safe_name}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Length": str(len(content)),
        },
    )


def _service(request: Request, context: RequestContext, session) -> DocumentVerificationService:
    return DocumentVerificationService(
        session,
        tenant_id=int(context.tenant_id or 1),
        artifact_store=request.app.state.runtime.artifact_store(),
        actor=context.actor,
    )
