"""Sanitize Gemini extraction drafts into accuracy-compatible golden JSON."""

from __future__ import annotations

import copy
import json
from datetime import datetime, timezone
from typing import Any, Mapping

from core.document_taxonomy import document_type_display

# Runtime / pipeline keys that must not appear in committed goldens.
_STRIP_TOP_LEVEL_KEYS = frozenset(
    {
        "_extraction_run_id",
        "_source_document_sha256",
        "_source_filename",
        "_original_extraction_result",
        "_duplicate_action",
        "_customer_suggestion",
        "_related_policy_candidates",
        "_review_confirm_customer_id",
        "_review_create_customer_name",
        "_review_deny_customer_match",
    }
)

# Editable scalar fields shown in the labeling form (accuracy critical defaults).
CRITICAL_POLICY_FIELDS: tuple[str, ...] = (
    "policy_number",
    "effective_date",
    "expiration_date",
    "carrier_name",
    "underwriter_name",
    "insured_name",
    "business_name",
    "naic_number",
)

META_FORM_FIELDS: tuple[str, ...] = (
    "carrier",
    "document_type",
    "policy_type",
    "compare_mode",
)

# Top-level list sections shown as dedicated review editors.
LIST_REVIEW_SECTIONS: tuple[str, ...] = (
    "coverages",
    "vehicles",
    "drivers",
)

# Prefer these order for other top-level review blocks (remainder follows).
OTHER_REVIEW_PRIORITY: tuple[str, ...] = (
    "classification",
    "compliance",
    "field_evidence",
    "coi_summary",
    "audits",
    "extraction_audit",
    "page_dimensions",
    "policy_data_source",
    "variant_status",
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _infer_compare_mode(payload: Mapping[str, Any]) -> str:
    coverages = payload.get("coverages")
    if isinstance(coverages, list) and any(
        isinstance(row, dict) and row.get("coverage_code") for row in coverages
    ):
        return "structured"
    return "flat"


def _infer_meta_from_draft(
    draft: Mapping[str, Any],
    *,
    requested_policy_type: str | None,
) -> dict[str, Any]:
    classification = draft.get("classification") if isinstance(draft.get("classification"), dict) else {}
    policy = draft.get("policy") if isinstance(draft.get("policy"), dict) else {}
    existing = draft.get("_meta") if isinstance(draft.get("_meta"), dict) else {}

    carrier = (
        existing.get("carrier")
        or policy.get("carrier_name")
        or "default"
    )
    if isinstance(carrier, str):
        carrier = carrier.strip().casefold() or "default"
    else:
        carrier = "default"

    document_type = (
        existing.get("document_type")
        or classification.get("document_type")
        or draft.get("document_type")
        or "unknown"
    )
    policy_type = (
        existing.get("policy_type")
        or requested_policy_type
        or classification.get("policy_type")
        or draft.get("policy_type")
        or "unknown"
    )
    compare_mode = existing.get("compare_mode") or _infer_compare_mode(draft)
    if compare_mode not in {"structured", "flat"}:
        compare_mode = _infer_compare_mode(draft)

    meta = dict(existing)
    meta.update(
        {
            "carrier": carrier,
            "document_type": document_type,
            "document_type_display": document_type_display(str(document_type)),
            "policy_type": policy_type,
            "compare_mode": compare_mode,
        }
    )
    return meta


def sanitize_draft(
    draft: Mapping[str, Any] | None,
    *,
    usage: Mapping[str, Any] | None = None,
    requested_policy_type: str | None = None,
    labeled_at: str | None = None,
    label_source: str = "gemini_draft_human_reviewed",
) -> dict[str, Any]:
    """Return a deep-copied golden payload from a Gemini draft.

    Preserves policy/coverages/vehicles/drivers and other domain keys.
    Strips runtime-only underscore keys. Stamps labeling provenance on ``_meta``.
    """
    source = copy.deepcopy(dict(draft or {}))
    for key in _STRIP_TOP_LEVEL_KEYS:
        source.pop(key, None)

    # Drop any other underscore-prefixed runtime keys except ``_meta``.
    for key in list(source.keys()):
        if isinstance(key, str) and key.startswith("_") and key != "_meta":
            source.pop(key, None)

    meta = _infer_meta_from_draft(source, requested_policy_type=requested_policy_type)
    meta["label_source"] = label_source
    meta["labeled_at"] = labeled_at or _utc_now_iso()

    model = None
    if isinstance(usage, Mapping):
        model = usage.get("model") or usage.get("extraction_model")
    if model:
        meta["draft_model"] = str(model)

    source["_meta"] = meta
    return source


def _paths_differ(left: Any, right: Any, *, prefix: str = "") -> list[dict[str, Any]]:
    if type(left) is not type(right) and not (
        isinstance(left, (int, float)) and isinstance(right, (int, float))
    ):
        return [{"path": prefix or "$", "draft": left, "reviewed": right}]
    if isinstance(left, dict) and isinstance(right, dict):
        keys = sorted(set(left) | set(right), key=lambda item: str(item))
        changes: list[dict[str, Any]] = []
        for key in keys:
            path = f"{prefix}.{key}" if prefix else str(key)
            if key not in left:
                changes.append({"path": path, "draft": None, "reviewed": right[key]})
            elif key not in right:
                changes.append({"path": path, "draft": left[key], "reviewed": None})
            else:
                changes.extend(_paths_differ(left[key], right[key], prefix=path))
        return changes
    if isinstance(left, list) and isinstance(right, list):
        if left == right:
            return []
        # Prefer whole-list replace recording when lengths/order differ a lot.
        if len(left) != len(right):
            return [{"path": prefix or "$", "draft": left, "reviewed": right}]
        changes = []
        for index, (left_item, right_item) in enumerate(zip(left, right)):
            path = f"{prefix}[{index}]"
            changes.extend(_paths_differ(left_item, right_item, prefix=path))
        return changes
    if left != right:
        return [{"path": prefix or "$", "draft": left, "reviewed": right}]
    return []


def compute_edit_diff(
    draft_golden: Mapping[str, Any] | None,
    reviewed_golden: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Field-level diff between immutable extract and human-reviewed golden."""
    left = copy.deepcopy(dict(draft_golden or {}))
    right = copy.deepcopy(dict(reviewed_golden or {}))
    # Provenance stamps should not count as content edits.
    for payload in (left, right):
        meta = payload.get("_meta")
        if isinstance(meta, dict):
            meta.pop("labeled_at", None)
            meta.pop("label_source", None)
            meta.pop("draft_model", None)
    changes = _paths_differ(left, right)
    return {
        "changed_count": len(changes),
        "changed_paths": [item["path"] for item in changes],
        "changes": changes,
    }


def section_display_name(section_key: str, document_type: str | None) -> str:
    """UI label for top-level extract keys (COI vs memorandum clarity)."""
    doc = str(document_type or "").strip()
    if section_key == "coi_summary":
        if doc == "memorandum":
            return "memorandum summary payload (stored as coi_summary)"
        if doc == "certificate_of_insurance":
            return "COI summary payload (coi_summary)"
        return "summary payload (stored as coi_summary)"
    if section_key == "policy_data_source":
        return "pipeline data source (coi_summary means summary extract path, not document type)"
    return section_key


def _coerce_scalar(raw: str, prior: Any) -> Any:
    text = raw if isinstance(raw, str) else str(raw)
    stripped = text.strip()
    if isinstance(prior, bool):
        return stripped.casefold() in {"1", "true", "yes", "y", "on"}
    if isinstance(prior, int) and not isinstance(prior, bool):
        if stripped == "":
            return None
        try:
            return int(stripped)
        except ValueError:
            return text
    if isinstance(prior, float):
        if stripped == "":
            return None
        try:
            return float(stripped)
        except ValueError:
            return text
    if prior is None and stripped == "":
        return None
    return text


def merge_form_edits(
    golden: Mapping[str, Any],
    *,
    policy_overrides: Mapping[str, str] | None = None,
    meta_overrides: Mapping[str, str] | None = None,
    section_overrides: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Apply form overrides onto a golden payload (policy, meta, list/other sections)."""
    merged = copy.deepcopy(dict(golden))
    policy = merged.get("policy")
    if not isinstance(policy, dict):
        policy = {}
        merged["policy"] = policy
    allowed_policy = set(policy_fields_for(merged))
    for key, value in (policy_overrides or {}).items():
        if key not in allowed_policy:
            continue
        prior = policy.get(key)
        policy[key] = _coerce_scalar(str(value), prior)

    meta = merged.get("_meta")
    if not isinstance(meta, dict):
        meta = {}
        merged["_meta"] = meta
    for key, value in (meta_overrides or {}).items():
        if key in META_FORM_FIELDS and str(value).strip():
            cleaned = str(value).strip()
            if key == "carrier":
                cleaned = cleaned.casefold()
            if key == "compare_mode" and cleaned not in {"structured", "flat"}:
                continue
            meta[key] = cleaned

    for key, value in (section_overrides or {}).items():
        if key in {"_meta", "policy"}:
            continue
        merged[key] = copy.deepcopy(value)
    return merged


def policy_fields_for(golden: Mapping[str, Any]) -> tuple[str, ...]:
    """Critical fields first, then any extra policy keys from the draft."""
    policy = golden.get("policy") if isinstance(golden.get("policy"), dict) else {}
    extra = [key for key in policy.keys() if key not in CRITICAL_POLICY_FIELDS]
    return CRITICAL_POLICY_FIELDS + tuple(extra)


def dumps_section(value: Any) -> str:
    return json.dumps(value, indent=2, ensure_ascii=True, default=str)


def list_section_tables(golden: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Build skim-friendly tables for coverages / vehicles / drivers."""
    sections: list[dict[str, Any]] = []
    for name in LIST_REVIEW_SECTIONS:
        rows = golden.get(name)
        if not isinstance(rows, list):
            rows = []
        columns: list[str] = []
        for row in rows:
            if isinstance(row, dict):
                for key in row.keys():
                    if key not in columns:
                        columns.append(str(key))
        display_rows: list[dict[str, str]] = []
        for row in rows:
            if not isinstance(row, dict):
                display_rows.append({col: "" for col in columns})
                continue
            display_rows.append(
                {
                    col: (
                        dumps_section(row[col])
                        if isinstance(row.get(col), (dict, list))
                        else ("" if row.get(col) is None else str(row.get(col)))
                    )
                    for col in columns
                }
            )
        sections.append(
            {
                "name": name,
                "count": len(rows),
                "columns": columns,
                "rows": display_rows,
                "json": dumps_section(rows),
            }
        )
    return sections


def other_section_editors(golden: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Remaining top-level keys (not meta/policy/list sections) as JSON editors."""
    reserved = {"_meta", "policy", *LIST_REVIEW_SECTIONS}
    keys = [key for key in golden.keys() if key not in reserved]
    ordered: list[str] = []
    for key in OTHER_REVIEW_PRIORITY:
        if key in keys:
            ordered.append(key)
    for key in keys:
        if key not in ordered:
            ordered.append(key)
    document_type = None
    meta = golden.get("_meta")
    if isinstance(meta, dict):
        document_type = meta.get("document_type")
    if not document_type:
        classification = golden.get("classification")
        if isinstance(classification, dict):
            document_type = classification.get("document_type")
    return [
        {
            "name": key,
            "label": section_display_name(key, str(document_type) if document_type else None),
            "json": dumps_section(golden.get(key)),
        }
        for key in ordered
    ]


def merge_json_editor(
    base_golden: Mapping[str, Any],
    raw_json: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Prefer a full JSON editor payload when provided; re-sanitize keys."""
    if raw_json is None:
        return copy.deepcopy(dict(base_golden))
    # Preserve labeling stamps if the editor omitted them.
    prior_meta = base_golden.get("_meta") if isinstance(base_golden.get("_meta"), dict) else {}
    sanitized = sanitize_draft(raw_json)
    meta = sanitized.setdefault("_meta", {})
    if isinstance(meta, dict):
        for key in ("label_source", "labeled_at", "draft_model"):
            if key not in meta and key in prior_meta:
                meta[key] = prior_meta[key]
        meta.setdefault("label_source", "gemini_draft_human_reviewed")
        meta.setdefault("labeled_at", _utc_now_iso())
    return sanitized


def policy_form_values(golden: Mapping[str, Any]) -> dict[str, str]:
    policy = golden.get("policy") if isinstance(golden.get("policy"), dict) else {}
    return {
        field: "" if policy.get(field) is None else str(policy.get(field))
        for field in policy_fields_for(golden)
    }


def meta_form_values(golden: Mapping[str, Any]) -> dict[str, str]:
    meta = golden.get("_meta") if isinstance(golden.get("_meta"), dict) else {}
    return {
        field: "" if meta.get(field) is None else str(meta.get(field))
        for field in META_FORM_FIELDS
    }
