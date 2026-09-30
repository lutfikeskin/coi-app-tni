"""Authenticated manual review of originals already registered in the private corpus."""

from __future__ import annotations

import hashlib
from urllib.parse import urlencode

import fitz
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from core.application.authorization import Capability
from core.application.context import RequestContext
from core.application.errors import (
    ApplicationValidationError,
    ResourceNotFoundError,
    StaleVersionError,
)
from core.application.evaluation_collection import private_path
from core.application.evaluation_collection_review import (
    collection_cases,
    load_case,
    protection_runs,
    record_extraction_job,
    save_pii_review,
)
from core.application.evaluation_corpus import (
    corpus_product_types,
    extractable_document_types,
    validate_corpus_intake,
)
from core.application.pdf_upload import DEFAULT_MAX_PDF_PAGES
from modules.extraction.identifier_detection import KINDS
from web.routes.shell import build_shell_context
from web.security.authorization import require_http_capability

router = APIRouter(prefix="/admin/evaluation-corpus/collections", tags=["evaluation-corpus"])
templates = Jinja2Templates(directory="web/templates")
_READ = Depends(require_http_capability(Capability.TELEMETRY_READ))
_WRITE = Depends(require_http_capability(Capability.EVALUATION_CORPUS_WRITE))
_PRIVATE_HEADERS = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}


def _case_href(collection, case_id):
    return f"/admin/evaluation-corpus/collections/{collection}/{case_id}"


def _selected_run(case, label):
    runs = protection_runs(case)
    if label:
        selected = next((r for r in runs if r["label"] == label), None)
        if selected is None:
            raise ResourceNotFoundError("Protection run was not found for this case.")
        return runs, selected
    return runs, runs[0] if runs else None


def _document_path(case, variant, label):
    if variant == "original":
        return case["original"]
    if variant != "protected":
        raise ResourceNotFoundError("Document variant was not found.")
    _, run = _selected_run(case, label)
    reference = run["result"].get("protected_reference") if run else None
    if not reference:
        raise ResourceNotFoundError("No protected PDF exists for this run.")
    path = private_path(case["root"], reference)
    if not path.is_file():
        raise ResourceNotFoundError("The protected PDF is unavailable.")
    return path


@router.get("/{collection}", response_class=HTMLResponse)
def collection_page(collection: str, request: Request, context: RequestContext = _READ):
    rows = collection_cases(collection)
    shell = build_shell_context(request, context)
    shell.update(
        page_title="Collection review",
        collection=collection,
        cases=rows,
        input_count=sum(row["copies"] for row in rows),
    )
    return templates.TemplateResponse(
        request=request,
        name="pages/evaluation_collection.html",
        context=shell,
        headers=_PRIVATE_HEADERS,
    )


@router.get("/{collection}/{case_id}", response_class=HTMLResponse)
def case_page(
    collection: str,
    case_id: str,
    request: Request,
    page: int = 1,
    run: str = "",
    context: RequestContext = _READ,
):
    case = load_case(collection, case_id)
    count = case["metadata"].get("page_count") or 0
    if count and not 1 <= page <= count:
        raise ApplicationValidationError("Choose a page within this document.")
    rows = collection_cases(collection)
    index = next(i for i, row in enumerate(rows) if row["case_id"] == case_id)
    runs, selected = _selected_run(case, run)
    report_current = bool(
        selected
        and selected["result"].get("annotations", {}).get("annotation_sha256")
        == hashlib.sha256(case["pii_path"].read_bytes()).hexdigest()
    )
    occurrences = [
        {**o, "index": i}
        for i, o in enumerate(case["pii"].get("occurrences", []))
        if o.get("page") == page
    ]
    latest_job = None
    if case["metadata"].get("latest_extraction_job_uuid"):
        with request.app.state.runtime.unit_of_work() as uow:
            latest_job = request.app.state.runtime.extraction_jobs(
                uow.session, actor=context.actor
            ).corpus_detail(case["metadata"]["latest_extraction_job_uuid"])
    shell = build_shell_context(request, context)
    shell.update(
        page_title="Document review",
        collection=collection,
        case=case,
        meta=case["metadata"],
        case_id=case_id,
        base=_case_href(collection, case_id),
        page=page,
        page_count=count,
        runs=runs,
        selected_run=selected,
        occurrences=occurrences,
        report_current=report_current,
        page_review=case["pii"].get("human_page_reviews", {}).get(str(page), {}),
        kinds=KINDS,
        previous_case=rows[index - 1]["case_id"] if index else None,
        next_case=rows[index + 1]["case_id"] if index + 1 < len(rows) else None,
        position=index + 1,
        total=len(rows),
        product_types=corpus_product_types(),
        document_types=extractable_document_types(),
        max_pages=DEFAULT_MAX_PDF_PAGES,
        extraction_enabled=request.app.state.web_settings.extraction_jobs_enabled,
        latest_job=latest_job,
    )
    return templates.TemplateResponse(
        request=request,
        name="pages/evaluation_collection_case.html",
        context=shell,
        headers=_PRIVATE_HEADERS,
    )


@router.get("/{collection}/{case_id}/document/{variant}")
def document(
    collection: str, case_id: str, variant: str, run: str = "", context: RequestContext = _READ
):
    case = load_case(collection, case_id)
    path = _document_path(case, variant, run)
    return Response(
        path.read_bytes(),
        media_type="application/pdf",
        headers={
            **_PRIVATE_HEADERS,
            "Content-Disposition": f'inline; filename="{case_id}-{variant}.pdf"',
        },
    )


@router.get("/{collection}/{case_id}/page/{variant}")
def page_image(
    collection: str,
    case_id: str,
    variant: str,
    page: int = 1,
    run: str = "",
    context: RequestContext = _READ,
):
    case = load_case(collection, case_id)
    path = _document_path(case, variant, run)
    try:
        with fitz.open(path) as pdf:
            if pdf.needs_pass or not 1 <= page <= pdf.page_count:
                raise ApplicationValidationError("The requested page is unavailable.")
            source = pdf[page - 1]
            # Bound memory for unusually large page dimensions; render every requested page in full.
            scale = min(2.2, 1800 / max(source.rect.width, source.rect.height))
            content = source.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False).tobytes(
                "png"
            )
    except (RuntimeError, ValueError):
        raise ApplicationValidationError("The requested PDF cannot be rendered.") from None
    return Response(content, media_type="image/png", headers=_PRIVATE_HEADERS)


@router.post("/{collection}/{case_id}/pii")
async def save_pii(
    collection: str, case_id: str, request: Request, context: RequestContext = _WRITE
):
    form = await request.form()
    try:
        page = int(form.get("page", ""))
        edits = {
            int(key.split(".")[1]): (
                str(form.get(key)),
                str(form.get(key.replace(".action", ".value"), "")),
            )
            for key in form
            if key.startswith("occurrence.") and key.endswith(".action")
        }
    except ValueError:
        raise ApplicationValidationError("Choose valid page and occurrence numbers.") from None
    if form.get("verdict") == "pass" and not form.get("run"):
        raise ApplicationValidationError(
            "Select a completed protection run before passing its page quality."
        )
    save_pii_review(
        collection,
        case_id,
        expected_version=str(form.get("version", "")),
        page=page,
        categories=form.getlist("categories"),
        complete=form.get("complete") == "1",
        verdict=str(form.get("verdict", "pending")),
        notes=str(form.get("notes", "")),
        edits=edits,
        new_kind=str(form.get("new_kind", "")),
        new_value=str(form.get("new_value", "")),
        new_location=str(form.get("new_location", "")),
        verify_new=form.get("verify_new") == "1",
        reviewer=str(context.user_id),
        protection_run=str(form.get("run", "")),
    )
    query = urlencode({"page": page, "saved": "pii", "run": str(form.get("run", ""))})
    return RedirectResponse(f"{_case_href(collection, case_id)}?{query}", status_code=303)


@router.post("/{collection}/{case_id}/extract")
async def extract_case(
    collection: str, case_id: str, request: Request, context: RequestContext = _WRITE
):
    form = await request.form()
    settings = request.app.state.web_settings
    if not settings.extraction_jobs_enabled:
        raise ApplicationValidationError("Extraction processing is not enabled.")
    if form.get("provider_confirmed") != "1":
        raise ApplicationValidationError(
            "Confirm this protected document's provider extraction before starting."
        )
    case = load_case(collection, case_id)
    version = str(form.get("version", ""))
    meta = case["metadata"]
    if (meta.get("page_count") or 0) > DEFAULT_MAX_PDF_PAGES:
        raise ApplicationValidationError(
            f"This document exceeds the existing {DEFAULT_MAX_PDF_PAGES}-page extraction limit. All original pages remain available for review."
        )
    if meta.get("inventory_status") != "readable":
        raise ApplicationValidationError(
            "This original needs a readable-document review before extraction."
        )
    intake = validate_corpus_intake(
        policy_type=str(form.get("policy_type", "")),
        document_type=str(form.get("document_type", "")),
        carrier=str(form.get("carrier", "")),
        tier="private",
        scanned=meta.get("pdf_kind") != "native",
        compare_mode="structured",
        source_filename=f"{case_id}.pdf",
    )
    key = f"collection-{collection}-{case_id}-{version}"  # Same reviewed form = same job.
    key = hashlib.sha256(key.encode()).hexdigest()
    with request.app.state.runtime.unit_of_work() as uow:
        service = request.app.state.runtime.extraction_jobs(uow.session, actor=context.actor)
        if meta.get("latest_extraction_job_uuid") and form.get("rerun") != "1":
            existing = service.corpus_detail(meta["latest_extraction_job_uuid"])
            if existing is not None:
                return RedirectResponse(
                    f"/admin/evaluation-corpus/jobs/{existing.snapshot.job_id}", status_code=303
                )
        if case["version"] != version:
            raise StaleVersionError("This case changed. Reload it before starting extraction.")
        created = service.create_corpus_pdf_job(
            content=case["original"].read_bytes(),
            filename=f"{case_id}.pdf",
            content_type="application/pdf",
            sha256=meta["document_sha256"],
            idempotency_key=key,
            intake=intake,
            force_refresh=True,
            max_bytes=settings.extraction_upload_max_bytes,
        )
        job_uuid = str(created.snapshot.job_id)
        service.link_corpus_collection(job_uuid, collection=collection, case_id=case_id)
        record_extraction_job(collection, case_id, expected_version=version, job_uuid=job_uuid)
        uow.commit()
    request.app.state.runtime.dispatch_job(job_uuid)
    return RedirectResponse(f"/admin/evaluation-corpus/jobs/{job_uuid}", status_code=303)
