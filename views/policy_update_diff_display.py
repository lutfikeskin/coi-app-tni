"""Human-readable formatters for policy update diff previews."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from core.coverage_ontology import COVERAGE_REGISTRY
from core.display_format import format_coverage_limit, format_deductible
from utils.vehicle_display import format_vehicle_label
from utils.vehicle_utils import parse_gvw_pounds, parse_vehicle_year

COLLECTION_FIELDS = frozenset(
    {"vehicles", "coverages", "drivers", "additional_interests"}
)

HIDDEN_FIELDS = frozenset(
    {
        "extraction_extras",
        "field_confidences",
        "classification_confidence",
        "classification_signals",
        "premium_audit_flag",
    }
)

FIELD_LABELS: dict[str, str] = {
    "carrier_name": "Carrier",
    "underwriter_name": "Underwriter",
    "naic_number": "NAIC",
    "effective_date": "Effective date",
    "expiration_date": "Expiration date",
    "premium": "Premium",
    "premium_amount": "Premium amount",
    "premium_currency": "Premium currency",
    "premium_source": "Premium source",
    "premium_synced_at": "Premium synced at",
    "premium_match_status": "Premium match status",
    "bitrix_deal_id": "Bitrix deal ID",
    "insured_name": "Insured name",
    "business_name": "Business name",
    "insured_address": "Insured address",
    "insured_city": "City",
    "insured_state_code": "State",
    "insured_zip": "ZIP",
    "financial_responsibility_name": "Financial responsibility",
    "policy_type": "Policy type",
    "account_type": "Account type",
    "document_type": "Document type",
    "status": "Status",
    "liability_limit": "Auto liability limit",
    "general_liability_limit": "General liability limit",
    "gl_occurrence_limit": "GL each occurrence",
    "gl_general_aggregate": "GL general aggregate",
    "gl_products_completed_operations_aggregate": "GL products/completed ops aggregate",
    "cargo_limit": "Cargo limit",
    "cargo_deductible": "Cargo deductible",
    "reefer_limit": "Reefer Breakdown limit",
    "reefer_deductible": "Reefer Breakdown deductible",
    "um_uim_limit": "UM/UIM limit",
    "med_pay_limit": "Med pay limit",
    "pip_limit": "PIP limit",
    "comp_deductible": "Comp deductible",
    "coll_deductible": "Coll deductible",
}

COLLECTION_LABELS: dict[str, str] = {
    "vehicles": "Vehicles",
    "coverages": "Coverages",
    "drivers": "Drivers",
    "additional_interests": "Additional interests",
}

INCOMING_COLLECTION_KEYS: dict[str, str] = {
    "vehicles": "vehicles",
    "coverages": "coverages",
    "drivers": "drivers",
    "additional_interests": "additional_interests",
}


@dataclass(frozen=True)
class ScalarChangeDisplay:
    field: str
    label: str
    old_display: str
    new_display: str


@dataclass(frozen=True)
class CollectionChangeDisplay:
    field: str
    label: str
    summary: str
    current_lines: list[str]
    incoming_lines: list[str]
    added_count: int
    removed_count: int


@dataclass(frozen=True)
class UpdateDiffDisplay:
    scalar_changes: list[ScalarChangeDisplay]
    collection_changes: list[CollectionChangeDisplay]

    @property
    def total_change_groups(self) -> int:
        return len(self.scalar_changes) + len(self.collection_changes)


def _field_label(field: str) -> str:
    return FIELD_LABELS.get(field, field.replace("_", " ").title())


def _collection_label(field: str) -> str:
    return COLLECTION_LABELS.get(field, _field_label(field))


def format_scalar_display(value: Any) -> str:
    if value is None:
        return "—"
    text = str(value).strip()
    if not text or text.lower() in {"none", "null", "nan"}:
        return "—"
    return text


def _pad_sig(sig: tuple | list, length: int) -> tuple[str, ...]:
    items = list(sig)
    while len(items) < length:
        items.append("")
    return tuple(str(v) if v is not None else "" for v in items[:length])


def _parse_int(value: str) -> int | None:
    if not value or not str(value).strip().isdigit():
        return None
    return int(value)


def format_vehicle_sig(sig: tuple | list) -> str:
    vin, year, make, model, gvw, vtype, chassis, body = _pad_sig(sig, 8)
    vehicle = {
        "vin": vin or None,
        "year": parse_vehicle_year(year) or year or None,
        "make": make or None,
        "model": model or None,
        "gvw": parse_gvw_pounds(gvw) or gvw or None,
        "type": vtype or None,
        "vehicle_type": vtype or None,
        "chassis": chassis or None,
        "body": body or None,
    }
    return format_vehicle_label(vehicle)


def format_driver_sig(sig: tuple | list) -> str:
    name, license_number, is_excluded = _pad_sig(sig, 3)
    label = name or "Driver"
    excluded = str(is_excluded).strip().lower() in {"true", "1", "yes"}
    if excluded:
        label = f"{label} (excluded)"
    if license_number:
        label = f"{label} — {license_number}"
    return label


def _coverage_dict_from_sig(sig: tuple | list) -> dict[str, Any]:
    (
        code,
        family,
        typ,
        vin,
        per_person,
        per_accident,
        per_occurrence,
        csl,
        aggregate,
        deductible,
        descriptor,
    ) = _pad_sig(sig, 11)
    cov: dict[str, Any] = {
        "coverage_code": code or None,
        "family": family or None,
        "type": typ or None,
        "vehicle_vin": vin or None,
        "per_person": _parse_int(per_person),
        "per_accident": _parse_int(per_accident),
        "per_occurrence": _parse_int(per_occurrence),
        "combined_single_limit": _parse_int(csl),
        "aggregate": _parse_int(aggregate),
        "deductible": _parse_int(deductible),
        "limit_descriptor": descriptor or None,
    }
    return {key: value for key, value in cov.items() if value not in (None, "")}


def format_coverage_sig(sig: tuple | list) -> str:
    cov = _coverage_dict_from_sig(sig)
    code = cov.get("coverage_code") or cov.get("type") or "Coverage"
    label = cov.get("type") or cov.get("display_name")
    if not label and cov.get("coverage_code"):
        reg = COVERAGE_REGISTRY.get(cov["coverage_code"]) or {}
        label = reg.get("display_name")
    family = cov.get("family")
    limit = format_coverage_limit(cov)
    deductible = format_deductible(cov.get("deductible")) if cov.get("deductible") else ""
    if label and label != code:
        parts = [str(label), f"({code})"]
    else:
        parts = [str(code)]
        if family and family != code:
            parts.append(f"({family})")
    line = " ".join(parts)
    if limit and limit != "N/A":
        line = f"{line} — {limit}"
    if deductible:
        line = f"{line}, ded {deductible}"
    vin = cov.get("vehicle_vin")
    if vin:
        line = f"{line} [{vin[-6:]}]" if len(vin) >= 6 else f"{line} [{vin}]"
    return line


def format_additional_interest_sig(sig: tuple | list) -> str:
    name, address, interest_type = _pad_sig(sig, 3)
    parts = [part for part in (name, interest_type, address) if part]
    return " — ".join(parts) if parts else "Additional interest"


def _format_collection_record(field: str, record: Any) -> str:
    if field == "vehicles":
        return format_vehicle_label(record)
    if field == "drivers":
        return format_driver_sig(
            (
                record.get("full_name") if isinstance(record, dict) else getattr(record, "full_name", ""),
                record.get("license_number") if isinstance(record, dict) else getattr(record, "license_number", ""),
                record.get("is_excluded") if isinstance(record, dict) else getattr(record, "is_excluded", ""),
            )
        )
    if field == "coverages":
        if isinstance(record, dict):
            return format_coverage_sig(
                (
                    record.get("coverage_code"),
                    record.get("family"),
                    record.get("type") or record.get("display_name"),
                    record.get("vehicle_vin"),
                    (record.get("limits") or {}).get("per_person", record.get("per_person")),
                    (record.get("limits") or {}).get("per_accident", record.get("per_accident")),
                    (record.get("limits") or {}).get("per_occurrence", record.get("per_occurrence")),
                    (record.get("limits") or {}).get("combined_single_limit", record.get("combined_single_limit")),
                    (record.get("limits") or {}).get("aggregate", record.get("aggregate")),
                    record.get("deductible"),
                    record.get("limit_descriptor"),
                )
            )
        return format_coverage_sig(
            (
                getattr(record, "coverage_code", None),
                getattr(record, "family", None),
                getattr(record, "type", None),
                getattr(getattr(record, "vehicle", None), "vin", None),
                getattr(record, "per_person", None),
                getattr(record, "per_accident", None),
                getattr(record, "per_occurrence", None),
                getattr(record, "combined_single_limit", None),
                getattr(record, "aggregate", None),
                getattr(record, "deductible", None),
                getattr(record, "limit_descriptor", None),
            )
        )
    if field == "additional_interests":
        if isinstance(record, dict):
            return format_additional_interest_sig(
                (record.get("name"), record.get("address"), record.get("interest_type"))
            )
        return format_additional_interest_sig(
            (
                getattr(record, "name", None),
                getattr(record, "address", None),
                getattr(record, "interest_type", None),
            )
        )
    return str(record)


def _format_collection_sig(field: str, sig: tuple | list) -> str:
    if field == "vehicles":
        return format_vehicle_sig(sig)
    if field == "drivers":
        return format_driver_sig(sig)
    if field == "coverages":
        return format_coverage_sig(sig)
    if field == "additional_interests":
        return format_additional_interest_sig(sig)
    return str(sig)


def _normalize_sig_set(sigs: Any) -> set[tuple[str, ...]]:
    if not isinstance(sigs, (list, tuple)):
        return set()
    normalized: set[tuple[str, ...]] = set()
    for sig in sigs:
        if isinstance(sig, (list, tuple)):
            normalized.add(tuple(str(v) if v is not None else "" for v in sig))
        else:
            normalized.add((str(sig),))
    return normalized


def _collection_delta_summary(label: str, added_count: int, removed_count: int) -> str:
    parts: list[str] = []
    if added_count:
        noun = "row" if added_count == 1 else "rows"
        parts.append(f"+{added_count} {noun} added")
    if removed_count:
        noun = "row" if removed_count == 1 else "rows"
        parts.append(f"−{removed_count} {noun} removed")
    if not parts:
        return f"{label}: updated"
    return f"{label}: {', '.join(parts)}"


def _incoming_collection_lines(field: str, incoming_payload: dict[str, Any] | None) -> list[str] | None:
    if not incoming_payload:
        return None
    key = INCOMING_COLLECTION_KEYS.get(field)
    if not key:
        return None
    records = incoming_payload.get(key) or []
    if not isinstance(records, list):
        return None
    return [_format_collection_record(field, record) for record in records]


def _current_collection_lines(field: str, current_payload: dict[str, Any] | None) -> list[str] | None:
    if not current_payload:
        return None
    key = INCOMING_COLLECTION_KEYS.get(field)
    if not key:
        return None
    records = current_payload.get(key) or []
    if not isinstance(records, list):
        return None
    return [_format_collection_record(field, record) for record in records]


def prepare_update_diff_display(
    changes: list[dict[str, Any]],
    *,
    incoming_payload: dict[str, Any] | None = None,
    current_payload: dict[str, Any] | None = None,
) -> UpdateDiffDisplay:
    scalar_changes: list[ScalarChangeDisplay] = []
    collection_changes: list[CollectionChangeDisplay] = []

    for change in changes:
        field = str(change.get("field") or "")
        if not field or field in HIDDEN_FIELDS:
            continue

        if field in COLLECTION_FIELDS:
            old_sigs = change.get("old_value") or []
            new_sigs = change.get("new_value") or []
            old_set = _normalize_sig_set(old_sigs)
            new_set = _normalize_sig_set(new_sigs)
            added_count = len(new_set - old_set)
            removed_count = len(old_set - new_set)
            label = _collection_label(field)
            current_lines = _current_collection_lines(field, current_payload)
            if current_lines is None:
                current_lines = sorted(_format_collection_sig(field, sig) for sig in old_sigs)
            incoming_lines = _incoming_collection_lines(field, incoming_payload)
            if incoming_lines is None:
                incoming_lines = sorted(_format_collection_sig(field, sig) for sig in new_sigs)
            collection_changes.append(
                CollectionChangeDisplay(
                    field=field,
                    label=label,
                    summary=_collection_delta_summary(label, added_count, removed_count),
                    current_lines=current_lines,
                    incoming_lines=incoming_lines,
                    added_count=added_count,
                    removed_count=removed_count,
                )
            )
            continue

        scalar_changes.append(
            ScalarChangeDisplay(
                field=field,
                label=_field_label(field),
                old_display=format_scalar_display(change.get("old_value")),
                new_display=format_scalar_display(change.get("new_value")),
            )
        )

    return UpdateDiffDisplay(
        scalar_changes=scalar_changes,
        collection_changes=collection_changes,
    )


def bullet_list_markdown(lines: list[str]) -> str:
    if not lines:
        return "_None_"
    return "\n".join(f"- {line}" for line in lines)
