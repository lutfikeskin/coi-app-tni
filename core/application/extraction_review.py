"""Build display-safe extraction review snapshots from durable result payloads."""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Mapping
from datetime import date, datetime
from typing import Any

from core.application.dto.extraction_review import (
    DUPLICATE_OUTCOME_LABELS,
    RELATIONSHIP_TYPE_LABELS,
    ExtractionReviewCollectionEditor,
    ExtractionReviewCustomerMatch,
    ExtractionReviewDiffRow,
    ExtractionReviewDuplicateSummary,
    ExtractionReviewEditableField,
    ExtractionReviewEditableRow,
    ExtractionReviewField,
    ExtractionReviewGlClassification,
    ExtractionReviewGlDetails,
    ExtractionReviewRead,
    ExtractionReviewRelatedPolicy,
    ExtractionReviewRow,
    ReviewCollectionOverrides,
)
from core.application.errors import ApplicationValidationError, FieldError
from core.application.policy_collection_edits import (
    COVERAGE_FIELDS,
    INTEREST_FIELDS,
    VEHICLE_FIELDS,
    parse_named_collections,
)
from core.application.policy_review import PolicyReviewPreview
from core.application.policy_update import CLASSIFICATIONS, UpdateMode, checked_update_mode
from core.collection_compare import (
    UpdateImpact,
    coverage_identity,
    coverage_record_from_row,
    limit_reductions,
    row_deltas,
)
from policyextract._util.naic import is_blank_naic, resolve_naic_number
from policyextract.ontology.registry import COVERAGE_REGISTRY
from policyextract.validation import (
    SystemReviewResult,
    derive_system_review_disposition,
    derive_system_review_from_payload,
)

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

REVIEW_POLICY_OVERRIDE_FIELDS: tuple[tuple[str, str, str], ...] = (
    ("insured_name", "Insured name", "text"),
    ("business_name", "Business name", "text"),
    ("financial_responsibility_name", "Financial responsibility", "text"),
    ("state", "Policy state", "text"),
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

_CONFIDENCE_LEVELS = frozenset({"high", "medium", "low"})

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
        if (
            isinstance(key, str)
            and key.startswith("_")
            and key
            not in {
                "_extraction_run_id",
                "_source_document_sha256",
            }
        ):
            continue
        cleaned[key] = value
    return cleaned


def normalize_policy_overrides(
    overrides: Mapping[str, Any] | None,
) -> dict[str, str]:
    """Validate and normalize form overrides; reject unknown keys."""
    if not overrides:
        return {}
    unknown = sorted(
        str(key) for key in overrides if str(key) not in ALLOWED_REVIEW_POLICY_OVERRIDE_KEYS
    )
    if unknown:
        raise ApplicationValidationError(
            "One or more review fields are not editable.",
            field_errors=tuple(
                FieldError(name, "This field cannot be edited on web review.") for name in unknown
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
    policy = merged.get("policy")
    if not isinstance(policy, dict):
        policy = {}
        merged["policy"] = policy
    # Resolve missing source data once, before applying operator edits. A blank
    # submitted value is intentional and survives every subsequent projection.
    raw = policy.get("naic_number")
    if is_blank_naic(raw):
        raw = policy.get("naic")
    if "naic_number" not in overrides:
        policy["naic_number"] = (
            resolve_naic_number(
                carrier_name=overrides.get("carrier_name", policy.get("carrier_name")),
                underwriter_name=overrides.get("underwriter_name", policy.get("underwriter_name")),
            )
            or ""
            if is_blank_naic(raw)
            else raw
        )
    merged["_review_policy_fields"] = list(overrides)
    merged["_review_omitted_naic"] = "naic_number" not in overrides and is_blank_naic(raw)
    policy.update(overrides)
    if "naic" in policy or ("naic_number" in overrides and overrides.get("naic_number")):
        policy["naic"] = policy.get("naic_number")
    return merged


def _str_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "1" if value else ""
    return str(value).strip()


def vehicle_drafts_from_payload(items: Any) -> list[dict[str, str]]:
    if not isinstance(items, list):
        return []
    drafts: list[dict[str, str]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        row = {field: _str_cell(item.get(field)) for field in VEHICLE_FIELDS}
        row["type"] = _str_cell(item.get("type") or item.get("vehicle_type"))
        drafts.append(row)
    return drafts


def driver_drafts_from_payload(items: Any) -> list[dict[str, str]]:
    if not isinstance(items, list):
        return []
    drafts: list[dict[str, str]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        full_name = item.get("full_name") or item.get("name") or ""
        excluded = item.get("is_excluded")
        drafts.append(
            {
                "full_name": _str_cell(full_name),
                "license_number": _str_cell(item.get("license_number")),
                "is_excluded": "1" if excluded in {True, "1", "true", "on", "yes"} else "",
            }
        )
    return drafts


def coverage_drafts_from_payload(items: Any) -> list[dict[str, str]]:
    if not isinstance(items, list):
        return []
    drafts: list[dict[str, str]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        record = coverage_record_from_row(item)
        for field, alias in (
            ("per_person", "limit_per_person"),
            ("per_accident", "limit_per_accident"),
            ("per_occurrence", "limit_property_damage"),
        ):
            if record[field] is None:
                record[field] = item.get(alias)
        drafts.append({field: _str_cell(record[field]) for field in COVERAGE_FIELDS})
    return drafts


def interest_drafts_from_payload(items: Any) -> list[dict[str, str]]:
    if not isinstance(items, list):
        return []
    drafts: list[dict[str, str]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        drafts.append({field: _str_cell(item.get(field)) for field in INTEREST_FIELDS})
    return drafts


def review_coverage_editor_blocker(coverages: Any) -> str | None:
    if not isinstance(coverages, list) or not coverages:
        return None
    for item in coverages:
        if not isinstance(item, dict):
            return (
                "Coverages in this snapshot are not ontology-editable. "
                "Save as-extracted, then edit coverages in Database."
            )
        code = str(item.get("coverage_code") or "").strip()
        if not code or code not in COVERAGE_REGISTRY:
            return (
                "Some coverages lack canonical ontology codes. "
                "Save as-extracted, then edit coverages in Database."
            )
    return None


def _editor_from_drafts(
    *,
    kind: str,
    drafts: list[dict[str, str]],
    errors: Mapping[int, Mapping[str, str]] | None = None,
    field_errors: Mapping[str, str] | None = None,
    collection_error: str = "",
    blocked_reason: str = "",
    enabled: bool = True,
) -> ExtractionReviewCollectionEditor:
    combined_errors = {index: dict(values) for index, values in (errors or {}).items()}
    for path, message in (field_errors or {}).items():
        match = re.fullmatch(rf"{kind}(?:\[(\d+)\]|\.(\d+))\.(.+)", path)
        if match:
            bracket_index, dot_index, key = match.groups()
            combined_errors.setdefault(int(bracket_index or dot_index), {}).setdefault(key, message)
    rows = tuple(
        ExtractionReviewEditableRow(
            index=index,
            values=dict(row),
            errors=combined_errors.get(index, {}),
        )
        for index, row in enumerate(drafts)
    )
    return ExtractionReviewCollectionEditor(
        kind=kind,
        rows=rows,
        collection_error=collection_error or "",
        blocked_reason=blocked_reason or "",
        enabled=enabled and not blocked_reason,
    )


def parse_review_collection_overrides(
    items: list[tuple[str, str]],
    *,
    flags: Mapping[str, bool],
) -> ReviewCollectionOverrides:
    """Parse collection form fields using shared policy_collection_edits validators."""
    kinds = tuple(
        kind for kind in ("vehicles", "drivers", "coverages", "interests") if flags.get(kind)
    )
    parsed = parse_named_collections(items, kinds=kinds) if kinds else {}
    vehicles = parsed.get("vehicles")
    drivers = parsed.get("drivers")
    coverages = parsed.get("coverages")
    interests = parsed.get("interests")
    return ReviewCollectionOverrides(
        vehicles=None if vehicles is None else vehicles.normalized,
        drivers=None if drivers is None else drivers.normalized,
        coverages=None if coverages is None else coverages.normalized,
        interests=None if interests is None else interests.normalized,
        vehicle_drafts=(
            vehicles.drafts
            if vehicles is not None
            else [
                {"vin": value}
                for key, value in items
                if key.startswith("vehicles.") and key.endswith(".vin")
            ]
            if coverages is not None
            else []
        ),
        driver_drafts=[] if drivers is None else drivers.drafts,
        coverage_drafts=[] if coverages is None else coverages.drafts,
        interest_drafts=[] if interests is None else interests.drafts,
        vehicle_errors={} if vehicles is None else vehicles.errors,
        driver_errors={} if drivers is None else drivers.errors,
        coverage_errors={} if coverages is None else coverages.errors,
        interest_errors={} if interests is None else interests.errors,
        collection_error=next(
            (
                result.collection_error
                for result in (vehicles, drivers, coverages, interests)
                if result is not None and result.collection_error
            ),
            None,
        ),
    )


def collection_editor_kwargs(overrides: ReviewCollectionOverrides | None) -> dict:
    """Keep submitted rows and errors visible in both policy and corpus review."""
    result = {}
    if overrides is not None:
        for name in ("vehicle", "driver", "coverage", "interest"):
            if getattr(overrides, f"{name}s") is not None:
                result[f"override_{name}_drafts"] = list(getattr(overrides, f"{name}_drafts"))
                result[f"{name}_editor_errors"] = getattr(overrides, f"{name}_errors")
    return result


INVALID_GL_DETAILS_ERROR_CODE = "validation.invalid_gl_details"
_GL_CHOICES = {
    "coverage_trigger": ({"occurrence", "claims_made", "unknown"}, "coverage trigger"),
    "aggregate_applies_per": (
        {"policy", "project", "location", "other", "unknown"},
        "aggregate basis",
    ),
    "deductible_or_sir_type": ({"deductible", "sir", "none", "unknown"}, "deductible/SIR type"),
    "deductible_or_sir_basis": ({"per_occurrence", "per_claim", "unknown"}, "deductible/SIR basis"),
}
_GL_TEXT_FIELDS = ("retroactive_date", "aggregate_applies_other_text")
_GL_ENDORSEMENT_FLAG_KEYS = (
    "additional_insured_ongoing_ops",
    "additional_insured_completed_ops",
    "primary_and_noncontributory",
    "waiver_of_subrogation",
    "per_project_aggregate",
    "per_location_aggregate",
)


def submitted_review_gl_details(form: Mapping[str, Any]) -> dict[str, Any] | None:
    """Keep editable GL values for redisplay, including invalid input and cleared fields."""
    classes = {}
    if form.get("gl_classes_present") == "1":
        rows = {}
        for name, value in form.items():
            match = re.fullmatch(
                r"gl_classes\.([0-9]{1,4})\.(class_code|description|premium_basis|exposure|location_number)",
                name,
            )
            if match:
                rows.setdefault(int(match[1]), {})[match[2]] = str(value).strip() or None
        classes[CLASSIFICATIONS] = [row for _, row in sorted(rows.items()) if any(row.values())]
    if str(form.get("gl_details_present") or "").strip() != "1":
        return classes or None

    def value(field: str) -> str:
        return str(form.get(f"gl_details.{field}") or "").strip()

    submitted: dict[str, Any] = {
        f"general_liability.{field}": value(field) or None
        for field in (*_GL_CHOICES, *_GL_TEXT_FIELDS, "deductible_or_sir_amount")
    }
    submitted["general_liability.endorsements"] = {
        **{
            flag: value(f"endorsement_{flag}").lower() in {"1", "true", "on", "yes"}
            for flag in _GL_ENDORSEMENT_FLAG_KEYS
        },
        "form_numbers": value("endorsement_form_numbers"),
    }
    return {**submitted, **classes}


def validate_review_gl_details(submitted: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Return normalized GL overrides for persistence without changing the submitted values."""
    if submitted is None:
        return None
    overrides = dict(submitted)
    if any(
        len(value or "") > _MAX_OVERRIDE_CHARS
        for row in submitted.get(CLASSIFICATIONS, [])
        for value in row.values()
    ):
        raise ApplicationValidationError(
            "A General Liability classification field is too long.",
            error_code=INVALID_GL_DETAILS_ERROR_CODE,
        )
    if "general_liability.endorsements" not in overrides:
        return overrides
    field_errors: list[FieldError] = []
    for field, (allowed, label) in _GL_CHOICES.items():
        key = f"general_liability.{field}"
        choice = (submitted[key] or "").lower()
        if choice and choice not in allowed:
            field_errors.append(FieldError(f"gl_details.{field}", f"Choose a valid {label}."))
        overrides[key] = choice or None

    endorsements = submitted["general_liability.endorsements"]
    raw_forms = endorsements["form_numbers"]
    text_fields = {field: submitted[f"general_liability.{field}"] for field in _GL_TEXT_FIELDS}
    text_fields["endorsement_form_numbers"] = raw_forms
    for field, raw in text_fields.items():
        if raw and len(raw) > _MAX_OVERRIDE_CHARS:
            field_errors.append(
                FieldError(f"gl_details.{field}", f"Limit is {_MAX_OVERRIDE_CHARS} characters.")
            )

    amount = submitted["general_liability.deductible_or_sir_amount"]
    if amount:
        digits = amount.replace("$", "").replace(",", "").strip()
        try:
            parsed_amount = int(digits) if digits.isdecimal() else None
        except ValueError:
            parsed_amount = None
        if parsed_amount is None:
            field_errors.append(
                FieldError(
                    "gl_details.deductible_or_sir_amount",
                    "Enter a non-negative whole dollar amount.",
                )
            )
        overrides["general_liability.deductible_or_sir_amount"] = parsed_amount

    if field_errors:
        raise ApplicationValidationError(
            "Correct the General Liability details before saving.",
            error_code=INVALID_GL_DETAILS_ERROR_CODE,
            field_errors=field_errors,
        )

    overrides["general_liability.endorsements"] = {
        **endorsements,
        "form_numbers": [item.strip() for item in re.split(r"[,;\n]+", raw_forms) if item.strip()],
    }
    return overrides


def review_product_extensions(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Resolve nested extraction values and the flat fields that override them."""
    from policyextract.model.from_payload import flatten_product_data_to_extensions

    combined = flatten_product_data_to_extensions(payload.get("product_data"))
    existing = payload.get("product_extensions")
    if isinstance(existing, Mapping):
        combined.update(existing)
    return combined


def apply_product_extension_overrides(
    payload: Mapping[str, Any],
    overrides: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Merge flattened ``product_data``, existing ``product_extensions``, and review overrides."""
    merged = copy.deepcopy(dict(payload))
    combined = review_product_extensions(merged)
    retroactive_date = "general_liability.retroactive_date"
    if combined.get(retroactive_date):
        combined[retroactive_date] = _html_date_field(combined[retroactive_date])[0]
    if isinstance(overrides, Mapping):
        endorsements = overrides.get("general_liability.endorsements")
        full_gl_form = isinstance(endorsements, Mapping) and all(
            flag in endorsements for flag in _GL_ENDORSEMENT_FLAG_KEYS
        )
        for key, value in overrides.items():
            if not isinstance(key, str) or "." not in key:
                continue
            # A full GL form posts even the blank controls and unchecked flags.
            # Keep missing facts absent, while accepting clears of existing values.
            if (
                full_gl_form
                and key.startswith("general_liability.")
                and key not in combined
                and value is None
            ):
                continue
            if full_gl_form and key == "general_liability.endorsements":
                prior = combined.get(key)
                prior = prior if isinstance(prior, Mapping) else {}
                supplied = {k: v for k, v in value.items() if prior.get(k) is not None or v}
                if not supplied:
                    continue
                value = {**prior, **supplied}
            combined[key] = copy.deepcopy(value)
    if combined:
        merged["product_extensions"] = combined
    return merged


def resolve_review_edits(
    payload: Mapping[str, Any],
    policy_overrides: Mapping[str, str] | None = None,
    collections: ReviewCollectionOverrides | None = None,
    product_extension_overrides: Mapping[str, Any] | None = None,
    *,
    update_mode: UpdateMode | None = None,
    source_reason_codes: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Apply edits to one private copy, then derive summaries from coverage rows."""
    from core.application.policy_normalization import adapt_extraction_coverages
    from policyextract._util.vehicle import normalize_vin

    policy_overrides = normalize_policy_overrides(policy_overrides)
    if collections is not None:
        raise_collection_validation_error(collections)
    merged = apply_policy_overrides(payload, policy_overrides)
    merged["update_mode"] = checked_update_mode(update_mode)
    merged["_source_reason_codes"] = source_reason_codes
    merged["_review_collections"] = [
        "additional_interests" if key == "interests" else key
        for key in ("vehicles", "drivers", "coverages", "interests")
        if collections is not None and getattr(collections, key) is not None
    ]
    merged["_review_extension_overrides"] = dict(product_extension_overrides or {})
    # The driver editor also accepts legacy rows with only a name.
    for driver in merged.get("drivers") or []:
        if isinstance(driver, dict) and not driver.get("full_name") and driver.get("name"):
            driver["full_name"] = driver["name"]
    if (
        product_extension_overrides is not None
        or merged.get("product_data")
        or merged.get("product_extensions")
    ):
        merged = apply_product_extension_overrides(merged, product_extension_overrides)
    if collections is None:
        adapt_extraction_coverages(merged)
        return merged
    if collections.vehicles is not None:
        merged["vehicles"] = copy.deepcopy(collections.vehicles)
    if collections.drivers is not None:
        merged["drivers"] = copy.deepcopy(collections.drivers)
    if collections.coverages is not None:
        merged["coverages"] = copy.deepcopy(collections.coverages)
        merged["_coverage_edits_resolved"] = True
    # Editors replace domain fields, not source annotations they cannot edit.
    for name, replacement, identity, source_fields in (
        (
            "vehicles",
            collections.vehicles,
            lambda row: normalize_vin(row.get("vin")),
            ("covered_auto_symbols", "radius_of_operation", "business_use_class"),
        ),
        (
            "coverages",
            collections.coverages,
            coverage_identity,
            ("hnoa_basis", "hnoa_attached_to", "is_stacked"),
        ),
    ):
        if replacement is None:
            continue
        for row in merged[name]:
            key = identity(row)
            originals = [
                source for source in payload.get(name, []) if key and identity(source) == key
            ]
            if len(originals) == 1:
                if name == "coverages" and collections.coverage_drafts:
                    # The editor posts the code, not these registry-derived labels.
                    for field in ("family", "type", "display_name"):
                        if field in originals[0]:
                            row[field] = originals[0][field]
                        else:
                            row.pop(field, None)
                for annotation in source_fields:
                    if annotation in originals[0]:
                        row.setdefault(annotation, copy.deepcopy(originals[0][annotation]))
    if collections.interests is not None:
        merged["additional_interests"] = copy.deepcopy(collections.interests)
        merged["interests"] = merged["additional_interests"]
    adapt_extraction_coverages(merged)
    return merged


def raise_collection_validation_error(overrides: ReviewCollectionOverrides) -> None:
    if not overrides.has_errors:
        return
    field_errors: list[FieldError] = []
    if overrides.collection_error:
        field_errors.append(FieldError("collections", overrides.collection_error))
    for index, row_errors in overrides.vehicle_errors.items():
        for field, message in row_errors.items():
            field_errors.append(FieldError(f"vehicles.{index}.{field}", message))
    for index, row_errors in overrides.driver_errors.items():
        for field, message in row_errors.items():
            field_errors.append(FieldError(f"drivers.{index}.{field}", message))
    for index, row_errors in overrides.coverage_errors.items():
        for field, message in row_errors.items():
            field_errors.append(FieldError(f"coverages.{index}.{field}", message))
    for index, row_errors in overrides.interest_errors.items():
        for field, message in row_errors.items():
            field_errors.append(FieldError(f"interests.{index}.{field}", message))
    raise ApplicationValidationError(
        "Correct the inventory fields before saving.",
        field_errors=tuple(field_errors),
    )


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


_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _html_date_field(value: Any) -> tuple[str, str]:
    """Normalize extracted dates for HTML date inputs.

    Browsers only populate ``<input type="date">`` when the value is YYYY-MM-DD.
    Extraction often returns MM/DD/YYYY (as printed on the PDF); without
    normalization the control renders blank even though the field has data.
    Unparseable printed strings fall back to ``type=text`` so the value stays visible.
    """
    if isinstance(value, datetime):
        return (value.date().isoformat(), "date")
    if isinstance(value, date):
        return (value.isoformat(), "date")
    raw = "" if value is None else str(value).strip()
    if not raw:
        return ("", "date")
    if _ISO_DATE_RE.fullmatch(raw):
        return (raw, "date")
    for pattern in ("%Y-%m-%d", "%m/%d/%Y", "%m-%d-%Y", "%Y/%m/%d", "%m/%d/%y"):
        try:
            return (datetime.strptime(raw, pattern).date().isoformat(), "date")
        except ValueError:
            continue
    return (raw, "text")


def _field_confidence_level(
    key: str, data: Mapping[str, Any], policy: Mapping[str, Any]
) -> str | None:
    """Return "high"/"medium"/"low", or None ("not scored")."""
    for source in (
        data.get("field_confidences") if isinstance(data, Mapping) else None,
        policy.get("field_confidences") if isinstance(policy, Mapping) else None,
    ):
        if isinstance(source, Mapping):
            raw = source.get(key)
            if raw in _CONFIDENCE_LEVELS:
                return str(raw)
    for source in (policy, data):
        if isinstance(source, Mapping):
            raw = source.get(f"{key}_confidence")
            if raw in _CONFIDENCE_LEVELS:
                return str(raw)
    return None


def _field_evidence_entry(key: str, data: Mapping[str, Any]) -> tuple[int | None, str]:
    """Return (page_number, snippet) for a tracked field, from field_evidence."""
    evidence = data.get("field_evidence") if isinstance(data, Mapping) else None
    if not isinstance(evidence, Mapping):
        return (None, "")
    entries = evidence.get(key)
    if not isinstance(entries, list) or not entries:
        return (None, "")
    first = entries[0]
    if not isinstance(first, Mapping):
        return (None, "")
    page = first.get("page_number")
    try:
        page_number = int(page) if page is not None else None
    except (TypeError, ValueError):
        page_number = None
    snippet = str(first.get("matched_text") or "").strip()
    if len(snippet) > _MAX_EVIDENCE_CHARS:
        snippet = snippet[: _MAX_EVIDENCE_CHARS - 1] + "…"
    return (page_number, snippet)


def _editable_policy_fields(
    data: Mapping[str, Any],
    *,
    can_edit: bool,
    field_errors: Mapping[str, str] | None = None,
    original_data: Mapping[str, Any] | None = None,
    confidence_filter: str = "",
) -> tuple[ExtractionReviewEditableField, ...]:
    if not can_edit:
        return ()
    policy = data.get("policy") if isinstance(data.get("policy"), dict) else {}
    original_policy = (
        original_data.get("policy")
        if isinstance(original_data, Mapping) and isinstance(original_data.get("policy"), dict)
        else policy
    )
    errors = field_errors or {}
    # The compatibility query is retained for links/bookmarks, but confidence
    # is historical model metadata and must not alter review field authority.
    rows: list[ExtractionReviewEditableField] = []
    for key, label, input_type in REVIEW_POLICY_OVERRIDE_FIELDS:
        confidence = _field_confidence_level(key, data, policy)
        page, snippet = _field_evidence_entry(key, data)
        extracted_raw = _raw_policy_value(original_policy, key)
        current_raw = _raw_policy_value(policy, key)
        if input_type == "date":
            current_value, field_input_type = _html_date_field(current_raw)
            extracted_value, _ = _html_date_field(extracted_raw)
        else:
            current_value = current_raw
            extracted_value = extracted_raw
            field_input_type = input_type
        rows.append(
            ExtractionReviewEditableField(
                name=key,
                label=label,
                input_type=field_input_type,
                value=current_value,
                error=str(errors.get(key) or ""),
                confidence=confidence,
                evidence_page=page,
                evidence_snippet=snippet,
                edited=current_value != extracted_value,
                extracted_value=extracted_value,
            )
        )
    return tuple(rows)


def _confidence_counts(fields: tuple[ExtractionReviewEditableField, ...]) -> tuple[int, int]:
    low = sum(1 for field in fields if field.confidence == "low")
    medium = sum(1 for field in fields if field.confidence == "medium")
    return (low, medium)


_KNOWN_TOP_LEVEL_KEYS = frozenset(
    {
        "policy",
        "coverages",
        "vehicles",
        "drivers",
        "additional_interests",
        "interests",
        "document_type",
        "classification",
        "extractable",
        "field_evidence",
        "field_confidences",
        "repair_notes",
        "extraction_notes",
        "warnings",
        "extraction_audit",
        "policy_type",
        "endorsement",
        "policy_data_source",
        "update_mode",
        "coi_summary",
        "message",
        "_extraction_run_id",
        "_source_document_sha256",
        "_related_policy_candidates",
        "_duplicate_action",
        "_original_extraction_result",
        # M9 validation is safe metadata; findings are presented through the
        # bounded M10 disposition codes rather than as generic payload fields.
        "validation",
        # The product module identity (product, VERSION, digest) recorded with
        # each result for cache validity; metadata, not policy content.
        "product_module",
        "product_data",
        "product_extensions",
    }
)


def _unknown_fields(data: Mapping[str, Any]) -> tuple[ExtractionReviewField, ...]:
    """Top-level result keys the adapter does not otherwise render."""
    if not isinstance(data, Mapping):
        return ()
    rows: list[ExtractionReviewField] = []
    for key, value in data.items():
        if key in _KNOWN_TOP_LEVEL_KEYS or key in _STRIP_PAYLOAD_KEYS:
            continue
        if value is None or value == "" or value == []:
            continue
        rows.append(ExtractionReviewField(label=str(key), value=_fmt_value(value)))
    return tuple(rows[:_MAX_EVIDENCE_FIELDS])


_ENDORSEMENT_FIELD_KEYS = (
    ("parent_policy_number", "Parent policy number"),
    ("endorsement_type", "Endorsement type"),
    ("endorsement_form_number", "Endorsement form number"),
    ("effective_date", "Effective date"),
    ("changes_summary", "Changes summary"),
)


def is_endorsement_payload(data: Mapping[str, Any]) -> bool:
    return bool(
        isinstance(data, Mapping) and data.get("policy_data_source") == "endorsement_summary"
    )


def _endorsement_fields(data: Mapping[str, Any]) -> tuple[ExtractionReviewField, ...]:
    endorsement = data.get("endorsement") if isinstance(data, Mapping) else None
    if not isinstance(endorsement, Mapping):
        return ()
    rows: list[ExtractionReviewField] = []
    for key, label in _ENDORSEMENT_FIELD_KEYS:
        value = endorsement.get(key)
        if value is None or value == "":
            continue
        rows.append(ExtractionReviewField(label=label, value=_fmt_value(value)))
    return tuple(rows)


def form_items_from_collection_drafts(
    *,
    vehicle_drafts: list[dict[str, str]] | None = None,
    driver_drafts: list[dict[str, str]] | None = None,
    coverage_drafts: list[dict[str, str]] | None = None,
    interest_drafts: list[dict[str, str]] | None = None,
) -> list[tuple[str, str]]:
    """Rebuild form-style items from stored review-draft row maps."""
    items: list[tuple[str, str]] = []
    for index, row in enumerate(vehicle_drafts or []):
        for field, value in row.items():
            items.append((f"vehicles.{index}.{field}", str(value)))
    for index, row in enumerate(driver_drafts or []):
        for field, value in row.items():
            items.append((f"drivers.{index}.{field}", str(value)))
    for index, row in enumerate(coverage_drafts or []):
        for field, value in row.items():
            items.append((f"coverages.{index}.{field}", str(value)))
    for index, row in enumerate(interest_drafts or []):
        for field, value in row.items():
            items.append((f"interests.{index}.{field}", str(value)))
    return items


def collection_overrides_from_draft_payload(
    payload: Mapping[str, Any],
) -> ReviewCollectionOverrides | None:
    """Parse a stored review_draft JSON blob into collection overrides."""
    flags_raw = payload.get("collection_flags") if isinstance(payload, Mapping) else None
    if not isinstance(flags_raw, dict):
        return None
    flags = {
        "vehicles": bool(flags_raw.get("vehicles")),
        "drivers": bool(flags_raw.get("drivers")),
        "coverages": bool(flags_raw.get("coverages")),
        "interests": bool(flags_raw.get("interests")),
    }
    if not any(flags.values()):
        return None

    def _draft_rows(key: str) -> list[dict[str, str]]:
        raw = payload.get(key)
        if not isinstance(raw, list):
            return []
        rows: list[dict[str, str]] = []
        for item in raw:
            if isinstance(item, dict):
                rows.append({str(k): "" if v is None else str(v) for k, v in item.items()})
        return rows

    items = form_items_from_collection_drafts(
        vehicle_drafts=_draft_rows("vehicle_drafts"),
        driver_drafts=_draft_rows("driver_drafts"),
        coverage_drafts=_draft_rows("coverage_drafts"),
        interest_drafts=_draft_rows("interest_drafts"),
    )
    return parse_review_collection_overrides(items, flags=flags)


def merge_collection_overrides_for_save(
    draft: ReviewCollectionOverrides | None,
    form: ReviewCollectionOverrides | None,
) -> ReviewCollectionOverrides | None:
    """Merge server draft ∪ form collections; form wins when a collection is present."""
    if form is None and draft is None:
        return None
    if form is None:
        return draft
    if draft is None:
        return form
    merged = {"collection_error": form.collection_error or draft.collection_error}
    for name in ("vehicle", "driver", "coverage", "interest"):
        collection = f"{name}s"
        source = form if getattr(form, collection) is not None else draft
        for field in (collection, f"{name}_drafts", f"{name}_errors"):
            merged[field] = getattr(source, field)
    return ReviewCollectionOverrides(**merged)


def _confidence_map(data: dict[str, Any], policy: dict[str, Any]) -> dict[str, Any]:
    conf = data.get("field_confidences") or policy.get("field_confidences") or {}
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


def _duplicate_summary(
    preview: PolicyReviewPreview | None,
) -> ExtractionReviewDuplicateSummary | None:
    if preview is None:
        return None
    info = preview.duplicate_info if isinstance(preview.duplicate_info, dict) else {}
    existing_id = info.get("existing_policy_id")
    try:
        existing_policy_id = int(existing_id) if existing_id is not None else None
    except (TypeError, ValueError):
        existing_policy_id = None
    change_count = None
    is_changed = False
    if isinstance(preview.diff_preview, dict):
        changes = preview.diff_preview.get("changes") or preview.diff_preview.get("field_changes")
        if isinstance(changes, list):
            change_count = len(changes)
        elif isinstance(preview.diff_preview.get("change_count"), int):
            change_count = int(preview.diff_preview["change_count"])
        is_changed = bool(preview.diff_preview.get("is_changed"))
    status = str(info.get("status") or "unknown")
    message = str(info.get("message") or info.get("reason") or info.get("status") or "").strip()
    existing_policy = (
        info.get("existing_policy") if isinstance(info.get("existing_policy"), dict) else {}
    )
    existing_number = str(
        (existing_policy or {}).get("policy_number") or info.get("existing_policy_number") or ""
    ).strip()
    create_new_allowed = status not in {
        "exact_policy_match",
        "exact_number_carrier_conflict",
    }
    outcome = DUPLICATE_OUTCOME_LABELS.get(status, status.replace("_", " ").title())
    if status == "exact_policy_match" and is_changed:
        outcome = "Existing policy found with differences"
    is_noop = (
        status == "exact_policy_match" and not is_changed and bool(preview.has_existing_policy)
    )
    return ExtractionReviewDuplicateSummary(
        status=status,
        action=str(preview.duplicate_action or ""),
        existing_policy_id=existing_policy_id,
        message=message[:400] if message else "No duplicate message.",
        change_count=change_count,
        has_existing_policy=bool(preview.has_existing_policy),
        outcome_label=outcome,
        create_new_allowed=create_new_allowed,
        is_noop=is_noop,
        existing_policy_number=existing_number,
    )


def _diff_change_kind(old_display: str, new_display: str) -> str:
    blank = {"—", "None", ""}
    old_blank = old_display in blank
    new_blank = new_display in blank
    if old_blank and not new_blank:
        return "added"
    if new_blank and not old_blank:
        return "removed"
    return "changed"


def _extension_changes(before, after):
    for key in sorted(before.keys() | after.keys()):
        old, new = before.get(key), after.get(key)
        if old == new:
            continue
        if key == "general_liability.endorsements":
            old, new = old or {}, new or {}
            for flag in sorted(old.keys() | new.keys()):
                if old.get(flag) != new.get(flag):
                    yield f"general_liability.{flag}", old.get(flag), new.get(flag)
        else:
            yield key, old, new


def build_diff_rows(
    preview: PolicyReviewPreview | None,
    *,
    edited_policy: Mapping[str, Any] | None = None,
    limit: int | None = 80,
) -> tuple[ExtractionReviewDiffRow, ...]:
    if preview is None or not isinstance(preview.diff_preview, dict):
        return ()
    changes = preview.diff_preview.get("changes") or []
    if not isinstance(changes, list):
        return ()
    edited = edited_policy if isinstance(edited_policy, Mapping) else {}
    # Lazy import: web.presenters.history_display is loaded via web/__init__.py →
    # web.app → extraction_jobs → this module, so a top-level import cycles.
    from web.presenters.history_display import (
        format_review_diff_pair,
        hide_in_minimal,
        history_field_label,
        history_minimal_value,
        review_collection_pair,
    )

    rows: list[ExtractionReviewDiffRow] = []

    def append_schedule(field, before_rows, after_rows):
        for old, new in row_deltas(field, before_rows or [], after_rows or []):
            label, before, after = review_collection_pair(field, old, new)
            kind = "removed" if new is None else "added" if old is None else "changed"
            if field == "coverages" and limit_reductions(old, new):
                kind = "reduced"
            rows.append(ExtractionReviewDiffRow(field, label, before, after, after, kind))

    for change in changes:
        if not isinstance(change, dict):
            continue
        field = str(change.get("field") or "").strip()
        if field == "premium_amount" and any(item.get("field") == "premium" for item in changes):
            continue
        if not field or hide_in_minimal(field):
            continue
        old_value = change.get("old_value")
        new_value = change.get("new_value")
        # PDF interests use the additions-only history formatter below. Only
        # an explicit editor replacement can remove an existing interest.
        if field in {"vehicles", "coverages", "drivers"} or (
            field == "additional_interests" and preview.interests_edited
        ):
            append_schedule(field, old_value, new_value)
            continue
        if field == "product_extensions":
            for key, old, new in _extension_changes(old_value, new_value):
                if key == CLASSIFICATIONS:
                    append_schedule(key, old, new)
                    continue
                label = " — ".join(history_field_label(piece) for piece in key.split("."))
                before, after = history_minimal_value(key, old), history_minimal_value(key, new)
                rows.append(
                    ExtractionReviewDiffRow(
                        key, label, before, after, after, _diff_change_kind(before, after)
                    )
                )
            continue
        formatted = format_review_diff_pair(field, old_value, new_value)
        if formatted is None and field not in edited:
            continue
        old_text, extracted_text = formatted or (
            history_minimal_value(field, old_value),
            history_minimal_value(field, new_value),
        )
        review_value = new_value
        if field in edited:
            review_value = edited.get(field)
        review_formatted = format_review_diff_pair(field, old_value, review_value)
        if review_formatted is None:
            edited_text = history_minimal_value(field, review_value)
        else:
            edited_text = review_formatted[1]
        if old_text == edited_text and old_text == extracted_text:
            continue
        kind = _diff_change_kind(old_text, edited_text)
        rows.append(
            ExtractionReviewDiffRow(
                field=field,
                label=history_field_label(field),
                database_value=old_text,
                extracted_value=extracted_text,
                edited_value=edited_text,
                change_kind=kind,
            )
        )
    rows.sort(key=lambda row: row.change_kind not in {"removed", "reduced"})
    return tuple(rows[:limit])


def build_customer_match_summary(
    resolved: Mapping[str, Any] | None,
    *,
    confirmed_customer_id: int | None = None,
    denied: bool = False,
    commercial_owner_name: str = "",
) -> ExtractionReviewCustomerMatch | None:
    if not isinstance(resolved, Mapping):
        return None
    confidence = str(resolved.get("confidence") or "none").strip().lower() or "none"
    customer = resolved.get("customer")
    customer_id = None
    customer_name = ""
    if customer is not None:
        raw_id = getattr(customer, "id", None)
        if raw_id is None and isinstance(customer, Mapping):
            raw_id = customer.get("id")
            customer_name = str(customer.get("full_name") or "").strip()
        else:
            customer_name = str(getattr(customer, "full_name", "") or "").strip()
        try:
            customer_id = int(raw_id) if raw_id is not None else None
        except (TypeError, ValueError):
            customer_id = None
    reason = str(resolved.get("match_reason") or resolved.get("reason") or "").strip()
    needs_confirm = customer_id is not None and not denied and confirmed_customer_id is None
    return ExtractionReviewCustomerMatch(
        confidence=confidence,
        customer_id=customer_id,
        customer_name=customer_name or "—",
        reason=reason[:400] if reason else "",
        needs_confirm=needs_confirm,
        confirmed_customer_id=confirmed_customer_id,
        denied=denied,
        commercial_owner_name=commercial_owner_name,
    )


def build_related_policy_summaries(
    candidates: list | tuple | None,
) -> tuple[ExtractionReviewRelatedPolicy, ...]:
    if not candidates:
        return ()
    rows: list[ExtractionReviewRelatedPolicy] = []
    for match in list(candidates)[:10]:
        if not isinstance(match, Mapping):
            continue
        policy = match.get("policy") if isinstance(match.get("policy"), Mapping) else {}
        try:
            policy_id = int(policy.get("id") or match.get("policy_id") or 0)
        except (TypeError, ValueError):
            continue
        if policy_id < 1:
            continue
        rel_type = str(match.get("relationship_type") or "related").strip()
        try:
            score = float(match.get("score") or 0.0)
        except (TypeError, ValueError):
            score = 0.0
        rows.append(
            ExtractionReviewRelatedPolicy(
                policy_id=policy_id,
                policy_number=str(policy.get("policy_number") or "—"),
                insured_name=str(policy.get("insured_name") or "—"),
                carrier_name=str(policy.get("carrier_name") or "—"),
                relationship_type=rel_type,
                relationship_label=RELATIONSHIP_TYPE_LABELS.get(
                    rel_type, rel_type.replace("_", " ").title()
                ),
                score_percent=f"{round(score * 100)}%",
            )
        )
    return tuple(rows)


def _gl_details_from_payload(
    data: Mapping[str, Any],
    *,
    policy_type: str | None,
    field_errors: Mapping[str, str] | None = None,
) -> ExtractionReviewGlDetails | None:
    from policyextract.model.from_payload import flatten_product_data_to_extensions

    extensions = flatten_product_data_to_extensions(data.get("product_data"))
    raw_ext = data.get("product_extensions")
    if isinstance(raw_ext, Mapping):
        extensions.update(dict(raw_ext))
    has_gl_ext = any(
        isinstance(key, str) and key.startswith("general_liability.") for key in extensions
    )
    if str(policy_type or "").strip().lower() != "general_liability" and not has_gl_ext:
        return None

    def _str_ext(name: str) -> str:
        val = extensions.get(f"general_liability.{name}")
        return "" if val is None else str(val).strip()

    retro_val, retro_input_type = _html_date_field(
        extensions.get("general_liability.retroactive_date")
    )
    ded_raw = extensions.get("general_liability.deductible_or_sir_amount")
    ded_amount = "" if ded_raw is None else str(ded_raw).strip()

    endorsements = extensions.get("general_liability.endorsements")
    if not isinstance(endorsements, Mapping):
        endorsements = {}
    forms_raw = endorsements.get("form_numbers")
    if isinstance(forms_raw, (list, tuple)):
        forms_text = ", ".join(str(item).strip() for item in forms_raw if str(item or "").strip())
    elif isinstance(forms_raw, str):
        forms_text = forms_raw.strip()
    else:
        forms_text = ""

    classifications_raw = extensions.get("general_liability.classifications")
    classifications: list[ExtractionReviewGlClassification] = []
    if isinstance(classifications_raw, (list, tuple)):
        for row in classifications_raw:
            if not isinstance(row, Mapping):
                continue
            classifications.append(
                ExtractionReviewGlClassification(
                    class_code=_str_cell(row.get("class_code")),
                    description=_str_cell(row.get("description")),
                    premium_basis=_str_cell(row.get("premium_basis")),
                    exposure=_str_cell(row.get("exposure")),
                    location_number=_str_cell(row.get("location_number")),
                )
            )

    gl_errors: dict[str, str] = {}
    for path, message in (field_errors or {}).items():
        if isinstance(path, str) and path.startswith("gl_details."):
            gl_errors[path.removeprefix("gl_details.")] = str(message)

    return ExtractionReviewGlDetails(
        coverage_trigger=_str_ext("coverage_trigger"),
        retroactive_date=retro_val,
        retroactive_date_input_type=retro_input_type,
        aggregate_applies_per=_str_ext("aggregate_applies_per"),
        aggregate_applies_other_text=_str_ext("aggregate_applies_other_text"),
        deductible_or_sir_type=_str_ext("deductible_or_sir_type"),
        deductible_or_sir_amount=ded_amount,
        deductible_or_sir_basis=_str_ext("deductible_or_sir_basis"),
        additional_insured_ongoing_ops=bool(endorsements.get("additional_insured_ongoing_ops")),
        additional_insured_completed_ops=bool(endorsements.get("additional_insured_completed_ops")),
        primary_and_noncontributory=bool(endorsements.get("primary_and_noncontributory")),
        waiver_of_subrogation=bool(endorsements.get("waiver_of_subrogation")),
        per_project_aggregate=bool(endorsements.get("per_project_aggregate")),
        per_location_aggregate=bool(endorsements.get("per_location_aggregate")),
        form_numbers=forms_text,
        classifications=tuple(classifications),
        errors=gl_errors,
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
    allow_skip: bool = True,
    draft_version: int = 0,
    has_draft: bool = False,
    review_state_token: str = "",
    policy_field_errors: Mapping[str, str] | None = None,
    override_vehicle_drafts: list[dict[str, str]] | None = None,
    override_driver_drafts: list[dict[str, str]] | None = None,
    override_coverage_drafts: list[dict[str, str]] | None = None,
    override_interest_drafts: list[dict[str, str]] | None = None,
    vehicle_editor_errors: Mapping[int, Mapping[str, str]] | None = None,
    driver_editor_errors: Mapping[int, Mapping[str, str]] | None = None,
    coverage_editor_errors: Mapping[int, Mapping[str, str]] | None = None,
    interest_editor_errors: Mapping[int, Mapping[str, str]] | None = None,
    collection_editor_error: str = "",
    original_data: Mapping[str, Any] | None = None,
    confidence_filter: str = "",
    system_review: SystemReviewResult | None = None,
    system_review_disposition: str | None = None,
    system_review_priority: int | None = None,
    system_reason_codes: tuple[str, ...] | None = None,
    has_source_document: bool = False,
    document_href: str | None = None,
    customer_match: ExtractionReviewCustomerMatch | None = None,
    related_policies: tuple[ExtractionReviewRelatedPolicy, ...] = (),
    selected_duplicate_action: str = "",
) -> ExtractionReviewRead:
    disposed = bool(review_disposition)
    if system_review is None and system_review_disposition is not None:
        try:
            system_review = SystemReviewResult(
                system_review_disposition,
                int(system_review_priority) if system_review_priority is not None else 2,
                tuple(system_reason_codes or ()),
            )
        except (TypeError, ValueError):
            system_review = None
    if system_review is None:
        system_review = (
            derive_system_review_from_payload(data)
            if data is not None
            else derive_system_review_disposition(None, None)
        )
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
            system_review_disposition=system_review.disposition,
            system_review_priority=system_review.priority,
            system_reason_codes=system_review.reason_codes,
            can_save=False,
            can_skip=allow_skip and not disposed,
            save_idempotency_key=save_idempotency_key,
            skip_idempotency_key=skip_idempotency_key,
            draft_version=0,
            has_draft=False,
            review_state_token=review_state_token,
        )

    cleaned = sanitize_extraction_payload(data)
    original_cleaned = (
        sanitize_extraction_payload(original_data) if original_data is not None else cleaned
    )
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

    can_skip = allow_skip and not disposed
    save_blocker = (
        (preview.diff_preview or {}).get("save_blocker", "")
        if preview and preview.has_existing_policy
        else ""
    )
    can_save = not disposed and extractable is not False and not save_blocker
    is_endorsement = is_endorsement_payload(cleaned)
    can_edit_scalars = can_save and not is_endorsement

    vehicle_editor = driver_editor = coverage_editor = interest_editor = None
    if can_edit_scalars:
        coverage_blocker = review_coverage_editor_blocker(cleaned.get("coverages"))
        vehicle_drafts = (
            override_vehicle_drafts
            if override_vehicle_drafts is not None
            else vehicle_drafts_from_payload(cleaned.get("vehicles"))
        )
        driver_drafts = (
            override_driver_drafts
            if override_driver_drafts is not None
            else driver_drafts_from_payload(cleaned.get("drivers"))
        )
        coverage_drafts = (
            override_coverage_drafts
            if override_coverage_drafts is not None
            else coverage_drafts_from_payload(cleaned.get("coverages"))
        )
        interest_drafts = (
            override_interest_drafts
            if override_interest_drafts is not None
            else interest_drafts_from_payload(
                cleaned.get("additional_interests") or cleaned.get("interests")
            )
        )
        vehicle_editor = _editor_from_drafts(
            kind="vehicles",
            drafts=vehicle_drafts,
            field_errors=policy_field_errors,
            errors=vehicle_editor_errors,
            collection_error=collection_editor_error,
        )
        driver_editor = _editor_from_drafts(
            kind="drivers",
            drafts=driver_drafts,
            field_errors=policy_field_errors,
            errors=driver_editor_errors,
            collection_error=collection_editor_error,
        )
        coverage_editor = _editor_from_drafts(
            kind="coverages",
            drafts=coverage_drafts,
            field_errors=policy_field_errors,
            errors=coverage_editor_errors,
            collection_error=collection_editor_error,
            blocked_reason=coverage_blocker or "",
            enabled=not bool(coverage_blocker),
        )
        interest_editor = _editor_from_drafts(
            kind="interests",
            drafts=interest_drafts,
            field_errors=policy_field_errors,
            errors=interest_editor_errors,
            collection_error=collection_editor_error,
        )

    editable_policy_fields = _editable_policy_fields(
        cleaned,
        can_edit=can_edit_scalars,
        field_errors=policy_field_errors,
        original_data=original_cleaned,
        confidence_filter=confidence_filter,
    )
    low_confidence_count, medium_confidence_count = _confidence_counts(editable_policy_fields)
    candidate = (
        (preview.prepared_candidate or {}) if preview and preview.has_existing_policy else {}
    )
    diff = (preview.diff_preview or {}) if preview and preview.has_existing_policy else {}
    diff_rows = build_diff_rows(preview, edited_policy=candidate.get("policy", policy), limit=None)
    selected_action = (selected_duplicate_action or "").strip()
    if not selected_action and preview is not None:
        selected_action = str(preview.duplicate_action or "")
    gl_details = _gl_details_from_payload(
        cleaned,
        policy_type=str(policy_type or ""),
        field_errors=policy_field_errors,
    )
    hide_empty_auto_schedules = str(policy_type or "").strip().lower() == "general_liability"

    return ExtractionReviewRead(
        job_uuid=job_uuid,
        available=True,
        unavailable_reason=save_blocker or None,
        display_filename=display_filename,
        extraction_run_id=extraction_run_id,
        document_type=_fmt_value(document_type),
        policy_type=_fmt_value(policy_type),
        extractable=extractable,
        classification_summary=_classification_summary(cleaned),
        policy_fields=_policy_fields(cleaned),
        editable_policy_fields=editable_policy_fields,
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
        system_review_disposition=system_review.disposition,
        system_review_priority=system_review.priority,
        system_reason_codes=system_review.reason_codes,
        can_save=can_save,
        can_skip=can_skip,
        save_idempotency_key=save_idempotency_key,
        skip_idempotency_key=skip_idempotency_key,
        vehicle_editor=vehicle_editor,
        driver_editor=driver_editor,
        coverage_editor=coverage_editor,
        interest_editor=interest_editor,
        draft_version=int(draft_version or 0),
        has_draft=bool(has_draft),
        review_state_token=review_state_token,
        has_source_document=has_source_document,
        document_href=document_href,
        is_endorsement=is_endorsement,
        endorsement_fields=_endorsement_fields(cleaned) if is_endorsement else (),
        unknown_fields=_unknown_fields(cleaned),
        low_confidence_count=low_confidence_count,
        medium_confidence_count=medium_confidence_count,
        confidence_filter=confidence_filter,
        customer_match=customer_match,
        diff_rows=diff_rows[:80],
        diff_count=len(diff_rows),
        impact=diff.get("impact", UpdateImpact()),
        update_mode=candidate.get("update_mode"),
        update_lock_reason=candidate.get("update_lock_reason", ""),
        update_notices=tuple(candidate.get("update_notices", ())),
        related_policies=related_policies,
        selected_duplicate_action=selected_action,
        gl_details=gl_details,
        hide_empty_auto_schedules=hide_empty_auto_schedules,
    )


# Manual Entry: the Process Policies "Manual Entry" form
# (views/process_policies.py) so a user without a PDF can still create a policy.
MANUAL_ENTRY_POLICY_TYPES: tuple[str, ...] = (
    "personal_auto",
    "commercial_auto",
    "general_liability",
    "bop",
    "commercial_package",
    "umbrella",
    "motor_truck_cargo",
    "unknown",
)

MANUAL_ENTRY_CONFIDENCE_LEVELS: tuple[str, ...] = ("high", "medium", "low")

MANUAL_ENTRY_TEXT_FIELDS: tuple[tuple[str, str, str], ...] = (
    ("carrier_name", "Carrier name", "text"),
    ("underwriter_name", "Underwriter name (legal entity)", "text"),
    ("policy_number", "Policy number", "text"),
    ("naic_number", "NAIC code", "text"),
    ("premium", "Premium", "text"),
    ("effective_date", "Effective date", "date"),
    ("expiration_date", "Expiration date", "date"),
    ("insured_name", "Insured name", "text"),
    ("insured_address", "Insured address", "text"),
    ("insured_city", "City", "text"),
    ("insured_state_code", "State", "text"),
    ("insured_zip", "ZIP code", "text"),
    ("liability_limit", "Liability limit", "text"),
    ("general_liability_limit", "GL limit", "text"),
    ("cargo_limit", "Cargo limit", "text"),
    ("cargo_deductible", "Cargo deductible", "text"),
    ("um_uim_limit", "UM/UIM", "text"),
    ("med_pay_limit", "Med Pay", "text"),
    ("pip_limit", "PIP", "text"),
    ("comp_deductible", "Comp deductible", "text"),
    ("coll_deductible", "Coll deductible", "text"),
)

_MANUAL_ENTRY_REQUIRED_FIELDS = ("policy_number", "insured_name")


def parse_manual_entry_form(form: Mapping[str, object]) -> dict[str, str]:
    """Validate and normalize the manual entry form."""
    values: dict[str, str] = {}
    for key, _label, _input_type in MANUAL_ENTRY_TEXT_FIELDS:
        raw = form.get(key)
        text = "" if raw is None else str(raw).strip()
        if len(text) > _MAX_OVERRIDE_CHARS:
            raise ApplicationValidationError(
                "A manual entry field is too long.",
                field_errors=(FieldError(key, f"Limit is {_MAX_OVERRIDE_CHARS} characters."),),
            )
        values[key] = text

    policy_type = str(form.get("policy_type") or "").strip()
    if policy_type not in MANUAL_ENTRY_POLICY_TYPES:
        policy_type = "commercial_auto"
    values["policy_type"] = policy_type

    confidence = str(form.get("classification_confidence") or "").strip()
    if confidence not in MANUAL_ENTRY_CONFIDENCE_LEVELS:
        confidence = "high"
    values["classification_confidence"] = confidence

    field_errors = [
        FieldError(name, "Required.")
        for name in _MANUAL_ENTRY_REQUIRED_FIELDS
        if not values.get(name)
    ]
    if field_errors:
        raise ApplicationValidationError(
            "Policy number and insured name are required.",
            field_errors=tuple(field_errors),
        )
    return values


def build_manual_entry_policy_payload(values: Mapping[str, str]) -> dict[str, object]:
    """Turn parsed manual-entry form values into the flat payload PolicyReviewService expects."""
    payload = {key: values.get(key, "") for key, _label, _input_type in MANUAL_ENTRY_TEXT_FIELDS}
    payload["policy_type"] = values.get("policy_type", "unknown")
    payload["classification_confidence"] = values.get("classification_confidence", "high")
    payload["classification_signals"] = ["Manual Entry"]
    return payload
