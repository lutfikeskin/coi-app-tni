"""Local-only gold fixture labeling UI (127.0.0.1)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from modules.coi import COIGenerator
from tools.gold_labeler.golden import (
    CRITICAL_POLICY_FIELDS,
    LIST_REVIEW_SECTIONS,
    META_FORM_FIELDS,
    compute_edit_diff,
    list_section_tables,
    merge_form_edits,
    merge_json_editor,
    meta_form_values,
    other_section_editors,
    policy_fields_for,
    policy_form_values,
    sanitize_draft,
)
from tools.gold_labeler.queue import ExtractQueue
from tools.gold_labeler.store import GoldLabelStore

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
store = GoldLabelStore()
extract_queue = ExtractQueue(store)

app = FastAPI(title="Gold fixture labeler", docs_url=None, redoc_url=None)


@app.on_event("startup")
def _startup() -> None:
    extract_queue.start()


POLICY_TYPE_CHOICES = (
    ("", "Auto (classifier)"),
    ("commercial_auto", "commercial_auto"),
    ("personal_auto", "personal_auto"),
)


def _has_api_key() -> bool:
    return bool((os.getenv("GEMINI_API_KEY") or "").strip())


def _next_doc_id(batch_id: str, current_doc_id: str) -> str | None:
    batch = store.load_batch(batch_id)
    ids = [doc.doc_id for doc in batch.docs]
    try:
        index = ids.index(current_doc_id)
    except ValueError:
        return None
    if index + 1 < len(ids):
        return ids[index + 1]
    return None


def _next_review_doc_id(batch_id: str, current_doc_id: str | None = None) -> str | None:
    """Prefer the next extracted doc after current; else first extracted overall."""
    batch = store.load_batch(batch_id)
    ids = [doc.doc_id for doc in batch.docs if doc.status == "extracted"]
    if not ids:
        return None
    if current_doc_id is None:
        return ids[0]
    try:
        # Walk full batch order from after current.
        all_ids = [doc.doc_id for doc in batch.docs]
        start = all_ids.index(current_doc_id) + 1
    except ValueError:
        return ids[0]
    for doc_id in all_ids[start:]:
        if doc_id in ids:
            return doc_id
    return None


def _load_working_golden(batch_id: str, doc_id: str) -> dict[str, Any]:
    golden = store.read_json(store.golden_path(batch_id, doc_id))
    if golden is not None:
        return golden
    return _baseline_from_draft(batch_id, doc_id)


def _baseline_from_draft(batch_id: str, doc_id: str) -> dict[str, Any]:
    """Sanitized immutable extract used as the pre-edit baseline."""
    draft = store.read_json(store.draft_path(batch_id, doc_id))
    if draft is None:
        return {"_meta": {}, "policy": {}}
    usage = store.read_json(store.usage_path(batch_id, doc_id)) or {}
    doc = store.get_doc(batch_id, doc_id)
    return sanitize_draft(
        draft,
        usage=usage,
        requested_policy_type=doc.requested_policy_type,
        label_source="gemini_draft",
    )


@app.get("/", response_class=HTMLResponse)
async def home(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            "policy_type_choices": POLICY_TYPE_CHOICES,
            "has_api_key": _has_api_key(),
        },
    )


@app.post("/batches")
async def create_batch(
    files: list[UploadFile] = File(...),
    policy_type: str = Form(""),
    auto_extract: str = Form("1"),
) -> RedirectResponse:
    uploads: list[tuple[str, bytes]] = []
    for upload in files:
        filename = upload.filename or "document.pdf"
        if not filename.lower().endswith(".pdf"):
            raise HTTPException(status_code=400, detail=f"Not a PDF: {filename}")
        content = await upload.read()
        if not content:
            raise HTTPException(status_code=400, detail=f"Empty file: {filename}")
        uploads.append((filename, content))
    if not uploads:
        raise HTTPException(status_code=400, detail="Upload at least one PDF.")
    requested = policy_type.strip() or None
    batch = store.create_batch(uploads, requested_policy_type=requested)
    if auto_extract == "1":
        if not _has_api_key():
            return RedirectResponse(
                url=f"/batch/{batch.batch_id}?flash=missing_api_key",
                status_code=303,
            )
        extract_queue.enqueue_pending(batch.batch_id)
    return RedirectResponse(url=f"/batch/{batch.batch_id}", status_code=303)


@app.get("/batch/{batch_id}", response_class=HTMLResponse)
async def batch_detail(request: Request, batch_id: str) -> HTMLResponse:
    try:
        batch = store.load_batch(batch_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    counts = store.queue_counts(batch_id)
    review_id = store.first_review_doc_id(batch_id)
    return templates.TemplateResponse(
        request=request,
        name="batch.html",
        context={
            "batch": batch,
            "counts": counts,
            "in_flight": store.extraction_in_flight(batch_id),
            "review_doc_id": review_id,
            "has_api_key": _has_api_key(),
            "flash": request.query_params.get("flash"),
        },
    )


@app.post("/batch/{batch_id}/extract-all")
async def extract_all(batch_id: str) -> RedirectResponse:
    if not _has_api_key():
        return RedirectResponse(
            url=f"/batch/{batch_id}?flash=missing_api_key",
            status_code=303,
        )
    try:
        store.load_batch(batch_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    extract_queue.enqueue_pending(batch_id)
    return RedirectResponse(url=f"/batch/{batch_id}", status_code=303)


@app.get("/batch/{batch_id}/review-next")
async def review_next(batch_id: str) -> RedirectResponse:
    doc_id = store.first_review_doc_id(batch_id)
    if doc_id is None:
        return RedirectResponse(
            url=f"/batch/{batch_id}?flash=nothing_to_review",
            status_code=303,
        )
    return RedirectResponse(url=f"/batch/{batch_id}/doc/{doc_id}", status_code=303)


@app.get("/batch/{batch_id}/doc/{doc_id}", response_class=HTMLResponse)
async def doc_detail(request: Request, batch_id: str, doc_id: str) -> HTMLResponse:
    try:
        doc = store.get_doc(batch_id, doc_id)
        batch = store.load_batch(batch_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    golden = _load_working_golden(batch_id, doc_id)
    baseline = _baseline_from_draft(batch_id, doc_id)
    draft_raw = store.read_json(store.draft_path(batch_id, doc_id))
    edit_diff = store.read_json(store.edit_diff_path(batch_id, doc_id))
    flash = request.query_params.get("flash")
    policy_fields = policy_fields_for(golden)
    meta = golden.get("_meta") if isinstance(golden.get("_meta"), dict) else {}
    return templates.TemplateResponse(
        request=request,
        name="doc.html",
        context={
            "batch": batch,
            "doc": doc,
            "golden": golden,
            "golden_json": json.dumps(golden, indent=2, ensure_ascii=True, default=str),
            "draft_json": json.dumps(draft_raw or baseline, indent=2, ensure_ascii=True, default=str),
            "has_reviewed_golden": store.golden_path(batch_id, doc_id).is_file(),
            "edit_diff": edit_diff,
            "document_type_display": meta.get("document_type_display")
            or meta.get("document_type")
            or "unknown",
            "policy_fields": policy_fields,
            "critical_policy_fields": CRITICAL_POLICY_FIELDS,
            "meta_fields": META_FORM_FIELDS,
            "policy_values": policy_form_values(golden),
            "meta_values": meta_form_values(golden),
            "list_sections": list_section_tables(golden),
            "other_sections": other_section_editors(golden),
            "next_doc_id": _next_doc_id(batch_id, doc_id),
            "next_review_doc_id": _next_review_doc_id(batch_id, doc_id),
            "flash": flash,
            "has_api_key": _has_api_key(),
            "in_flight": doc.status in {"queued", "extracting"},
        },
    )


@app.get("/batch/{batch_id}/doc/{doc_id}/pdf")
async def doc_pdf(batch_id: str, doc_id: str) -> FileResponse:
    try:
        path = store.pdf_path(batch_id, doc_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return FileResponse(path, media_type="application/pdf", filename=f"{doc_id}.pdf")


@app.get("/batch/{batch_id}/doc/{doc_id}/coi-preview")
async def doc_coi_preview(batch_id: str, doc_id: str) -> FileResponse:
    """Generate an ACORD COI PDF from the current working extract for verification."""
    try:
        store.get_doc(batch_id, doc_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    golden = _load_working_golden(batch_id, doc_id)
    policy = golden.get("policy") if isinstance(golden.get("policy"), dict) else {}
    policy_data = dict(policy)
    policy_data.setdefault("coi_type", "Additional Insured")
    holder = {
        "name": "GOLD LABEL REVIEW HOLDER",
        "address": "Verification only — not a real certificate",
        "city": str(policy_data.get("insured_city") or "N/A"),
        "state": str(policy_data.get("insured_state_code") or "NA"),
        "zip": str(policy_data.get("insured_zip") or "00000"),
    }
    try:
        pdf_bytes = COIGenerator().generate_coi(policy_data, holder)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=500,
            detail=f"COI generation failed: {exc.__class__.__name__}: {exc}",
        ) from exc
    if not pdf_bytes:
        raise HTTPException(status_code=500, detail="COI generation returned empty PDF")
    out = store.coi_preview_path(batch_id, doc_id)
    out.write_bytes(pdf_bytes)
    return FileResponse(
        out,
        media_type="application/pdf",
        filename=f"{doc_id}_coi_preview.pdf",
    )


@app.post("/batch/{batch_id}/doc/{doc_id}/extract")
async def extract_doc(batch_id: str, doc_id: str) -> RedirectResponse:
    if not _has_api_key():
        return RedirectResponse(
            url=f"/batch/{batch_id}/doc/{doc_id}?flash=missing_api_key",
            status_code=303,
        )
    try:
        doc = store.get_doc(batch_id, doc_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    # Allow re-queue from error / pending / extracted (re-run).
    if doc.status in {"queued", "extracting"}:
        return RedirectResponse(
            url=f"/batch/{batch_id}/doc/{doc_id}?flash=already_queued",
            status_code=303,
        )
    if doc.status in {"extracted", "saved"}:
        doc.status = "pending"
        store.update_doc(batch_id, doc)
    extract_queue.enqueue(batch_id, doc_id)
    return RedirectResponse(
        url=f"/batch/{batch_id}/doc/{doc_id}?flash=queued",
        status_code=303,
    )


@app.post("/batch/{batch_id}/doc/{doc_id}/save")
async def save_doc(request: Request, batch_id: str, doc_id: str) -> RedirectResponse:
    try:
        doc = store.get_doc(batch_id, doc_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    form = await request.form()
    use_raw = str(form.get("use_raw_json") or "") == "1"
    raw_json_text = str(form.get("raw_json") or "")

    base = _load_working_golden(batch_id, doc_id)
    if use_raw:
        try:
            parsed = json.loads(raw_json_text) if raw_json_text.strip() else None
        except json.JSONDecodeError:
            return RedirectResponse(
                url=f"/batch/{batch_id}/doc/{doc_id}?flash=json_invalid",
                status_code=303,
            )
        if parsed is not None and not isinstance(parsed, dict):
            return RedirectResponse(
                url=f"/batch/{batch_id}/doc/{doc_id}?flash=json_invalid",
                status_code=303,
            )
        golden = merge_json_editor(base, parsed if isinstance(parsed, dict) else None)
    else:
        policy_fields = policy_fields_for(base)
        # Include any policy_* keys posted (covers dynamic extra fields).
        policy_overrides: dict[str, str] = {}
        for key in form.keys():
            key_s = str(key)
            if key_s.startswith("policy_"):
                policy_overrides[key_s[len("policy_") :]] = str(form.get(key) or "")
        for field in policy_fields:
            policy_overrides.setdefault(field, str(form.get(f"policy_{field}") or ""))

        meta_overrides = {
            field: str(form.get(f"meta_{field}") or "")
            for field in META_FORM_FIELDS
        }

        section_overrides: dict[str, Any] = {}
        for name in (*LIST_REVIEW_SECTIONS,):
            raw = str(form.get(f"section_{name}") or "").strip()
            if not raw:
                continue
            try:
                parsed_section = json.loads(raw)
            except json.JSONDecodeError:
                return RedirectResponse(
                    url=f"/batch/{batch_id}/doc/{doc_id}?flash=json_invalid",
                    status_code=303,
                )
            section_overrides[name] = parsed_section

        for key in form.keys():
            key_s = str(key)
            if not key_s.startswith("other_"):
                continue
            name = key_s[len("other_") :]
            raw = str(form.get(key) or "").strip()
            if not raw:
                continue
            try:
                section_overrides[name] = json.loads(raw)
            except json.JSONDecodeError:
                return RedirectResponse(
                    url=f"/batch/{batch_id}/doc/{doc_id}?flash=json_invalid",
                    status_code=303,
                )

        usage = store.read_json(store.usage_path(batch_id, doc_id)) or {}
        golden = sanitize_draft(
            base,
            usage=usage,
            requested_policy_type=doc.requested_policy_type,
            label_source="gemini_draft_human_reviewed",
        )
        golden = merge_form_edits(
            golden,
            policy_overrides=policy_overrides,
            meta_overrides=meta_overrides,
            section_overrides=section_overrides,
        )

    # Always stamp reviewed provenance on save.
    meta = golden.setdefault("_meta", {})
    if isinstance(meta, dict):
        meta["label_source"] = "gemini_draft_human_reviewed"
        meta.setdefault("document_type_display", meta.get("document_type"))

    baseline = _baseline_from_draft(batch_id, doc_id)
    edit_diff = compute_edit_diff(baseline, golden)
    store.write_json(store.golden_path(batch_id, doc_id), golden)
    store.write_json(store.edit_diff_path(batch_id, doc_id), edit_diff)
    store.export_saved_pair(batch_id, doc_id)
    doc.status = "saved"
    doc.error = None
    store.update_doc(batch_id, doc)

    if str(form.get("save_and_next") or "") == "1":
        next_review = _next_review_doc_id(batch_id, doc_id)
        if next_review:
            return RedirectResponse(
                url=f"/batch/{batch_id}/doc/{next_review}?flash=saved",
                status_code=303,
            )
        return RedirectResponse(
            url=f"/batch/{batch_id}?flash=review_complete",
            status_code=303,
        )
    return RedirectResponse(
        url=f"/batch/{batch_id}/doc/{doc_id}?flash=saved",
        status_code=303,
    )
