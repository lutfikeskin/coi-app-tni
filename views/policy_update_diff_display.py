"""Human-readable formatters for policy update diff previews."""

# Streamlit UI (pre-HTMX-migration) — new UI work goes in web/presenters +
# web/templates; do not extend this module.

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Any

from core.collection_compare import (
    additional_interest_compare_sig,
    coverage_compare_sig,
    coverage_identity_from_sig,
    driver_compare_sig,
    vehicle_compare_sig,
)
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
    modified_pairs: list[tuple[str, str]]
    modified_count: int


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


def _normalize_sigs(sigs: Any) -> list[tuple[str, ...]]:
    if not isinstance(sigs, (list, tuple)):
        return []
    normalized: list[tuple[str, ...]] = []
    for sig in sigs:
        if isinstance(sig, (list, tuple)):
            normalized.append(tuple(str(v) if v is not None else "" for v in sig))
        else:
            normalized.append((str(sig),))
    return normalized


def _collection_delta_summary(
    label: str,
    added_count: int,
    removed_count: int,
    modified_count: int = 0,
) -> str:
    parts: list[str] = []
    if added_count:
        noun = "row" if added_count == 1 else "rows"
        parts.append(f"+{added_count} {noun} added")
    if removed_count:
        noun = "row" if removed_count == 1 else "rows"
        parts.append(f"−{removed_count} {noun} removed")
    if modified_count:
        noun = "row" if modified_count == 1 else "rows"
        parts.append(f"~{modified_count} {noun} modified")
    if not parts:
        return f"{label}: updated"
    return f"{label}: {', '.join(parts)}"


def _record_signature(field: str, record: Any) -> tuple[str, ...] | None:
    if field == "vehicles":
        return vehicle_compare_sig(record)
    if field == "drivers":
        return driver_compare_sig(record)
    if field == "coverages":
        return coverage_compare_sig(record)
    if field == "additional_interests":
        return additional_interest_compare_sig(record)
    return None


def _payload_records(field: str, payload: dict[str, Any] | None) -> list[Any] | None:
    if not payload:
        return None
    key = INCOMING_COLLECTION_KEYS.get(field)
    records = payload.get(key) if key else None
    return records if isinstance(records, list) else None


def _lines_for_signatures(
    field: str,
    signatures: list[tuple[str, ...]],
    payload: dict[str, Any] | None,
) -> list[str]:
    """Render only changed rows, preserving payload casing whenever available."""

    remaining = Counter(signatures)
    lines: list[str] = []
    records = _payload_records(field, payload)
    if records is not None:
        for record in records:
            signature = _record_signature(field, record)
            if signature is not None and remaining[signature] > 0:
                lines.append(_format_collection_record(field, record))
                remaining[signature] -= 1
    for signature in sorted(remaining.elements()):
        lines.append(_format_collection_sig(field, signature))
    return lines


def _coverage_modification_pairs(
    old_sigs: list[tuple[str, ...]],
    new_sigs: list[tuple[str, ...]],
    old_remaining: Counter[tuple[str, ...]],
    new_remaining: Counter[tuple[str, ...]],
    current_payload: dict[str, Any] | None,
    incoming_payload: dict[str, Any] | None,
) -> list[tuple[str, str]]:
    """Pair only a uniquely identifiable old/new coverage row; never guess duplicates."""
    old_by_identity: dict[tuple[str, str], list[tuple[str, ...]]] = defaultdict(list)
    new_by_identity: dict[tuple[str, str], list[tuple[str, ...]]] = defaultdict(list)
    for signature in old_sigs:
        identity = coverage_identity_from_sig(signature)
        if identity is not None:
            old_by_identity[identity].append(signature)
    for signature in new_sigs:
        identity = coverage_identity_from_sig(signature)
        if identity is not None:
            new_by_identity[identity].append(signature)

    pairs: list[tuple[str, str]] = []
    for identity in sorted(set(old_by_identity) & set(new_by_identity)):
        old_rows = old_by_identity[identity]
        new_rows = new_by_identity[identity]
        if len(old_rows) != 1 or len(new_rows) != 1:
            continue
        old_sig, new_sig = old_rows[0], new_rows[0]
        if old_sig == new_sig or old_remaining[old_sig] <= 0 or new_remaining[new_sig] <= 0:
            continue
        old_remaining[old_sig] -= 1
        new_remaining[new_sig] -= 1
        pairs.append(
            (
                _lines_for_signatures("coverages", [old_sig], current_payload)[0],
                _lines_for_signatures("coverages", [new_sig], incoming_payload)[0],
            )
        )
    return pairs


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
            old_sigs = _normalize_sigs(change.get("old_value") or [])
            new_sigs = _normalize_sigs(change.get("new_value") or [])
            old_counts = Counter(old_sigs)
            new_counts = Counter(new_sigs)
            shared_counts = old_counts & new_counts
            old_remaining = old_counts - shared_counts
            new_remaining = new_counts - shared_counts
            modified_pairs: list[tuple[str, str]] = []
            if field == "coverages":
                modified_pairs = _coverage_modification_pairs(
                    old_sigs,
                    new_sigs,
                    old_remaining,
                    new_remaining,
                    current_payload,
                    incoming_payload,
                )
            removed_sigs = sorted(old_remaining.elements())
            added_sigs = sorted(new_remaining.elements())
            added_count = len(added_sigs)
            removed_count = len(removed_sigs)
            modified_count = len(modified_pairs)
            label = _collection_label(field)
            current_lines = _lines_for_signatures(field, removed_sigs, current_payload)
            incoming_lines = _lines_for_signatures(field, added_sigs, incoming_payload)
            collection_changes.append(
                CollectionChangeDisplay(
                    field=field,
                    label=label,
                    summary=_collection_delta_summary(
                        label,
                        added_count,
                        removed_count,
                        modified_count,
                    ),
                    current_lines=current_lines,
                    incoming_lines=incoming_lines,
                    added_count=added_count,
                    removed_count=removed_count,
                    modified_pairs=modified_pairs,
                    modified_count=modified_count,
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
