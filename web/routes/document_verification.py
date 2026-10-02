"""Admin check of a returned PDF against the documents this agency issued."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from core import business_time
from core.application.authorization import Capability
from core.application.context import RequestContext
from core.application.document_verification import (
    DocumentVerificationService,
    VerificationResult,
)
from core.application.errors import ApplicationError, PayloadTooLargeError
from core.application.pdf_upload import DEFAULT_MAX_PDF_BYTES, validate_pdf_magic_and_type
from web.htmx import HTMX_VARY_HEADERS, wants_fragment_response
from web.routes.shell import build_shell_context
from web.security.authorization import require_http_capability

router = APIRouter(tags=["document-verification"])
templates = Jinja2Templates(directory="web/templates")

VERIFY_PATH = "/admin/document-verification"
VERIFY_MAX_BYTES = DEFAULT_MAX_PDF_BYTES


def _page(
    request: Request,
    context: RequestContext,
    *,
    result: VerificationResult | None = None,
    filename: str = "",
    error: str = "",
    status_code: int = 200,
):
    issued_label = (
        business_time.format_datetime(result.issued.issued_at)
        if result is not None and result.issued is not None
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


@router.get(VERIFY_PATH, response_class=HTMLResponse)
def document_verification_page(
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.DOCUMENT_VERIFY)),
):
    return _page(request, context)


@router.post(VERIFY_PATH, response_class=HTMLResponse)
async def verify_document(
    request: Request,
    file: UploadFile = File(...),
    context: RequestContext = Depends(require_http_capability(Capability.DOCUMENT_VERIFY)),
):
    """Check one uploaded PDF. Nothing is stored; the result is shown on the page."""
    filename = (file.filename or "").replace("\\", "/").split("/")[-1][:180]
    try:
        content = await _read_pdf(file)
    except ApplicationError as exc:
        return _page(request, context, filename=filename, error=str(exc.detail), status_code=422)
    with request.app.state.runtime.unit_of_work() as uow:
        service = DocumentVerificationService(uow.session, tenant_id=int(context.tenant_id or 1))
        result = service.verify(content)
    return _page(request, context, result=result, filename=filename)
