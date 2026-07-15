"""Build display-safe extraction review snapshots from durable result payloads."""

from __future__ import annotations

import copy
import json
from typing import Any, Mapping

from core.application.dto.extraction_review import (
    ExtractionReviewDuplicateSummary,
    ExtractionReviewEditableField,
    ExtractionReviewField,
    ExtractionReviewRead,
    ExtractionReviewRow,
)
from core.application.errors import ApplicationValidationError, FieldError
from core.application.policy_review import PolicyReviewPreview

_STRIP_PAYLOAD_KEYS = frozenset(
    {
        "raw_model",
        "model_response",
        "raw_response",
        "pdf_bytes",
        "prompt",
        "api_key",
        "_raw",
        "gemini_response",
    }
)

_POLICY_FIELD_KEYS = (
    ("insured_name", "Insured name"),
    ("personal_name", "Personal name"),
    ("business_name", "Business name"),
    ("policy_number", "Policy number"),
    ("carrier_name", "Carrier"),
    ("insurance_company", "Insurance company"),
    ("naic", "NAIC"),
    ("effective_date", "Effective date"),
    ("expiration_date", "Expiration date"),
    ("policy_type", "Policy type"),
    ("producer_name", "Producer"),
    ("mailing_address", "Mailing address"),
)

# Wave 3 Inc 5: overview scalars editable on web review (collections stay Streamlit).
REVIEW_POLICY_OVERRIDE_FIELDS: tuple[tuple[str, str, str], ...] = (
    ("insured_name", "Insured name", "text"),
    ("business_name", "Business name", "text"),
    ("policy_number", "Policy number", "text"),
    ("carrier_name", "Carrier", "text"),
    ("underwriter_name", "Underwriter", "text"),
    ("naic_number", "NAIC number", "text"),
    ("effective_date", "Effective date", "date"),
    ("expiration_date", "Expiration date", "date"),
    ("premium", "Premium", "text"),
    ("insured_address", "Insured address", "text"),
    ("insured_city", "City", "text"),
    ("insured_state_code", "State code", "text"),
    ("insured_zip", "ZIP code", "text"),
)

ALLOWED_REVIEW_POLICY_OVERRIDE_KEYS = frozenset(
    key for key, _label, _input_type in REVIEW_POLICY_OVERRIDE_FIELDS
)

_MAX_COLLECTION_ROWS = 40
_MAX_EVIDENCE_FIELDS = 40
_MAX_EVIDENCE_CHARS = 160
_MAX_REPAIR_NOTES = 20
_MAX_OVERRIDE_CHARS = 500


def sanitize_extraction_payload(data: Mapping[str, Any] | None) -> dict[str, Any]:
    if not isinstance(data, dict):
        return {}
    cleaned: dict[str, Any] = {}
    for key, value in data.items():
        if key in _STRIP_PAYLOAD_KEYS:
            continue
        if isinstance(key, str) and key.startswith("_") and key not in {
            "_extraction_run_id",
            "_source_document_sha256",
        }:
            continue
        cleaned[key] = value
    return cleaned


def normalize_policy_overrides(
    overrides: Mapping[str, Any] | None,
) -> dict[str, str]:
    """Validate and normalize form overrides; reject unknown keys."""
    if not overrides:
        return {}
    unknown = sorted(str(key) for key in overrides if str(key) not in ALLOWED_REVIEW_POLICY_OVERRIDE_KEYS)
    if unknown:
        raise ApplicationValidationError(
            "One or more review fields are not editable.",
            field_errors=tuple(
                FieldError(name, "This field cannot be edited on web review.")
                for name in unknown
            ),
        )
    cleaned: dict[str, str] = {}
    for key, _label, _input_type in REVIEW_POLICY_OVERRIDE_FIELDS:
        if key not in overrides:
            continue
        raw = overrides.get(key)
        if raw is None:
            text = ""
        else:
            text = str(raw).strip()
        if len(text) > _MAX_OVERRIDE_CHARS:
            raise ApplicationValidationError(
                "A review field is too long.",
                field_errors=(FieldError(key, f"Limit is {_MAX_OVERRIDE_CHARS} characters."),),
            )
        cleaned[key] = text
    return cleaned


def apply_policy_overrides(
    payload: Mapping[str, Any],
    overrides: Mapping[str, str],
) -> dict[str, Any]:
    """Return a deep copy of payload with overview scalars merged into policy{}."""
    merged = copy.deepcopy(dict(payload))
    if not overrides:
        return merged
    policy = merged.get("policy")
    if not isinstance(policy, dict):
        policy = {}
        merged["policy"] = policy
    for key, value in overrides.items():
        policy[key] = value
        if key == "naic_number":
            # Keep legacy alias in sync when present in extraction payloads.
            if "naic" in policy or value:
                policy["naic"] = value
    return merged


def _fmt_value(value: Any) -> str:
    if value is None or value == "":
        return "—"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (list, dict)):
        try:
            text = json.dumps(value, ensure_ascii=True, sort_keys=True)
        except TypeError:
            text = str(value)
        if len(text) > _MAX_EVIDENCE_CHARS:
            return text[: _MAX_EVIDENCE_CHARS - 1] + "…"
        return text
    text = str(value).strip()
    if not text:
        return "—"
    if len(text) > 500:
        return text[:499] + "…"
    return text


def _raw_policy_value(policy: Mapping[str, Any], key: str) -> str:
    value = policy.get(key)
    if (value is None or value == "") and key == "naic_number":
        value = policy.get("naic")
    if value is None:
        return ""
    return str(value).strip()


def _editable_policy_fields(
    data: Mapping[str, Any],
    *,
    can_edit: bool,
) -> tuple[ExtractionReviewEditableField, ...]:
    if not can_edit:
        return ()
    policy = data.get("policy") if isinstance(data.get("policy"), dict) else {}
    rows: list[ExtractionReviewEditableField] = []
    for key, label, input_type in REVIEW_POLICY_OVERRIDE_FIELDS:
        rows.append(
            ExtractionReviewEditableField(
                name=key,
                label=label,
                input_type=input_type,
                value=_raw_policy_value(policy, key),
            )
        )
    return tuple(rows)


def _confidence_map(data: dict[str, Any], policy: dict[str, Any]) -> dict[str, Any]:
    conf = (
        data.get("field_confidences")
        or policy.get("field_confidences")
        or {}
    )
    return conf if isinstance(conf, dict) else {}


def _fmt_confidence(raw: Any) -> str | None:
    if raw is None or raw == "":
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        text = str(raw).strip()
        return text or None
    if 0.0 <= value <= 1.0:
        return f"{value * 100:.0f}%"
    return f"{value:.2f}"


def _policy_fields(data: dict[str, Any]) -> tuple[ExtractionReviewField, ...]:
    policy = data.get("policy") if isinstance(data.get("policy"), dict) else {}
    confidences = _confidence_map(data, policy)
    rows: list[ExtractionReviewField] = []
    for key, label in _POLICY_FIELD_KEYS:
        value = policy.get(key)
        if value is None or value == "":
            value = data.get(key)
        if value is None or value == "":
            continue
        rows.append(
            ExtractionReviewField(
                label=label,
                value=_fmt_value(value),
                confidence=_fmt_confidence(confidences.get(key)),
            )
        )
    return tuple(rows)


def _row_from_mapping(
    item: Mapping[str, Any],
    keys: tuple[tuple[str, str], ...],
) -> ExtractionReviewRow:
    cells: dict[str, str] = {}
    for key, label in keys:
        if key in item and item.get(key) not in (None, ""):
            cells[label] = _fmt_value(item.get(key))
    if not cells:
        for key, value in list(item.items())[:6]:
            if key in _STRIP_PAYLOAD_KEYS or str(key).startswith("_"):
                continue
            cells[str(key)] = _fmt_value(value)
    return ExtractionReviewRow(cells=cells)


def _collection_rows(
    items: Any,
    keys: tuple[tuple[str, str], ...],
) -> tuple[tuple[ExtractionReviewRow, ...], bool]:
    if not isinstance(items, list):
        return (), False
    truncated = len(items) > _MAX_COLLECTION_ROWS
    rows: list[ExtractionReviewRow] = []
    for item in items[:_MAX_COLLECTION_ROWS]:
        if isinstance(item, dict):
            rows.append(_row_from_mapping(item, keys))
    return tuple(rows), truncated


def _evidence_fields(data: dict[str, Any]) -> tuple[ExtractionReviewField, ...]:
    evidence = data.get("field_evidence")
    if not isinstance(evidence, dict):
        return ()
    rows: list[ExtractionReviewField] = []
    for key, value in list(evidence.items())[:_MAX_EVIDENCE_FIELDS]:
        if key in _STRIP_PAYLOAD_KEYS:
            continue
        snippet = value
        if isinstance(value, dict):
            snippet = value.get("text") or value.get("snippet") or value.get("quote") or value
        text = _fmt_value(snippet)
        if len(text) > _MAX_EVIDENCE_CHARS:
            text = text[: _MAX_EVIDENCE_CHARS - 1] + "…"
        rows.append(ExtractionReviewField(label=str(key), value=text))
    return tuple(rows)


def _repair_notes(data: dict[str, Any]) -> tuple[str, ...]:
    notes: list[str] = []
    for key in ("repair_notes", "extraction_notes", "warnings"):
        raw = data.get(key)
        if isinstance(raw, str) and raw.strip():
            notes.append(raw.strip()[:300])
        elif isinstance(raw, list):
            for item in raw:
                if isinstance(item, str) and item.strip():
                    notes.append(item.strip()[:300])
                elif isinstance(item, dict):
                    msg = item.get("message") or item.get("note") or item.get("text")
                    if msg:
                        notes.append(str(msg).strip()[:300])
    audit = data.get("extraction_audit")
    if isinstance(audit, dict):
        for key in ("backfilled_coverages", "signal_warnings"):
            raw = audit.get(key)
            if isinstance(raw, list) and raw:
                notes.append(f"{key.replace('_', ' ')}: {len(raw)}")
    return tuple(notes[:_MAX_REPAIR_NOTES])


def _classification_summary(data: dict[str, Any]) -> str:
    classification = data.get("classification")
    parts: list[str] = []
    doc_type = data.get("document_type")
    if isinstance(classification, dict):
        doc_type = doc_type or classification.get("document_type")
        product = classification.get("policy_type") or classification.get("product_type")
        if product:
            parts.append(f"Product: {_fmt_value(product)}")
        goal = classification.get("extraction_goal")
        if goal:
            parts.append(f"Goal: {_fmt_value(goal)}")
    if doc_type:
        parts.insert(0, f"Document: {_fmt_value(doc_type)}")
    extractable = data.get("extractable")
    if extractable is not None:
        parts.append(f"Extractable: {_fmt_value(extractable)}")
    return " · ".join(parts) if parts else "—"


def _duplicate_summary(preview: PolicyReviewPreview | None) -> ExtractionReviewDuplicateSummary | None:
    if preview is None:
        return None
    info = preview.duplicate_info if isinstance(preview.duplicate_info, dict) else {}
    existing_id = info.get("existing_policy_id")
    try:
        existing_policy_id = int(existing_id) if existing_id is not None else None
    except (TypeError, ValueError):
        existing_policy_id = None
    change_count = None
    if isinstance(preview.diff_preview, dict):
        changes = preview.diff_preview.get("changes") or preview.diff_preview.get("field_changes")
        if isinstance(changes, list):
            change_count = len(changes)
        elif isinstance(preview.diff_preview.get("change_count"), int):
            change_count = int(preview.diff_preview["change_count"])
    message = str(info.get("message") or info.get("reason") or info.get("status") or "").strip()
    return ExtractionReviewDuplicateSummary(
        status=str(info.get("status") or "unknown"),
        action=str(preview.duplicate_action or ""),
        existing_policy_id=existing_policy_id,
        message=message[:400] if message else "No duplicate message.",
        change_count=change_count,
        has_existing_policy=bool(preview.has_existing_policy),
    )


def build_extraction_review_read(
    *,
    job_uuid: str,
    display_filename: str,
    extraction_run_id: int | None,
    data: Mapping[str, Any] | None,
    preview: PolicyReviewPreview | None,
    available: bool = True,
    unavailable_reason: str | None = None,
    review_disposition: str | None = None,
    review_policy_id: int | None = None,
    save_idempotency_key: str = "",
    skip_idempotency_key: str = "",
) -> ExtractionReviewRead:
    disposed = bool(review_disposition)
    if not available:
        return ExtractionReviewRead(
            job_uuid=job_uuid,
            available=False,
            unavailable_reason=unavailable_reason
            or "Re-upload the PDF to generate a reviewable extraction snapshot.",
            display_filename=display_filename,
            extraction_run_id=extraction_run_id,
            document_type="—",
            policy_type="—",
            extractable=None,
            classification_summary="—",
            review_disposition=review_disposition,
            review_policy_id=review_policy_id,
            can_save=False,
            can_skip=False,
            save_idempotency_key=save_idempotency_key,
            skip_idempotency_key=skip_idempotency_key,
        )

    cleaned = sanitize_extraction_payload(data)
    policy = cleaned.get("policy") if isinstance(cleaned.get("policy"), dict) else {}
    coverages, coverage_truncated = _collection_rows(
        cleaned.get("coverages"),
        (
            ("coverage_type", "Type"),
            ("coverage_code", "Code"),
            ("limit_amount", "Limit"),
            ("limit_structure", "Structure"),
            ("deductible", "Deductible"),
        ),
    )
    vehicles, vehicle_truncated = _collection_rows(
        cleaned.get("vehicles"),
        (
            ("year", "Year"),
            ("make", "Make"),
            ("model", "Model"),
            ("vin", "VIN"),
            ("gvw", "GVW"),
        ),
    )
    drivers, driver_truncated = _collection_rows(
        cleaned.get("drivers"),
        (
            ("name", "Name"),
            ("license_number", "License"),
            ("license_state", "State"),
            ("dob", "DOB"),
        ),
    )
    interests, interest_truncated = _collection_rows(
        cleaned.get("additional_interests") or cleaned.get("interests"),
        (
            ("name", "Name"),
            ("interest_type", "Type"),
            ("address", "Address"),
        ),
    )
    document_type = cleaned.get("document_type")
    if not document_type and isinstance(cleaned.get("classification"), dict):
        document_type = cleaned["classification"].get("document_type")
    policy_type = (
        policy.get("policy_type")
        or cleaned.get("policy_type")
        or (
            cleaned["classification"].get("policy_type")
            if isinstance(cleaned.get("classification"), dict)
            else None
        )
    )
    extractable = cleaned.get("extractable")
    if extractable is not None:
        extractable = bool(extractable)

    can_skip = not disposed
    can_save = not disposed and extractable is not False

    return ExtractionReviewRead(
        job_uuid=job_uuid,
        available=True,
        unavailable_reason=None,
        display_filename=display_filename,
        extraction_run_id=extraction_run_id,
        document_type=_fmt_value(document_type),
        policy_type=_fmt_value(policy_type),
        extractable=extractable,
        classification_summary=_classification_summary(cleaned),
        policy_fields=_policy_fields(cleaned),
        editable_policy_fields=_editable_policy_fields(cleaned, can_edit=can_save),
        coverages=coverages,
        vehicles=vehicles,
        drivers=drivers,
        interests=interests,
        evidence_fields=_evidence_fields(cleaned),
        repair_notes=_repair_notes(cleaned),
        duplicate=_duplicate_summary(preview),
        coverage_truncated=coverage_truncated,
        vehicle_truncated=vehicle_truncated,
        driver_truncated=driver_truncated,
        interest_truncated=interest_truncated,
        review_disposition=review_disposition,
        review_policy_id=review_policy_id,
        can_save=can_save,
        can_skip=can_skip,
        save_idempotency_key=save_idempotency_key,
        skip_idempotency_key=skip_idempotency_key,
    )
