"""Human-readable policy history value formatting for the HTMX history page."""

from __future__ import annotations

import json
import re
from collections import Counter
from datetime import datetime
from typing import Any

from core import business_time
from policyextract._util.vehicle import parse_gvw_pounds, parse_vehicle_year
from policyextract.ontology.display import format_coverage_limit, format_deductible
from policyextract.ontology.registry import COVERAGE_REGISTRY
from utils.vehicle_display import format_vehicle_label

# Stored as naive UTC; shown in Eastern time.
TIMESTAMP_FIELDS = frozenset({"premium_synced_at"})
HIDDEN_IN_MINIMAL = frozenset(
    {
        "extraction_extras",
        "field_confidences",
        "classification_confidence",
        "classification_signals",
        "premium_audit_flag",
    }
)

COLLECTION_FIELDS = frozenset({"vehicles", "drivers", "coverages", "additional_interests"})

EVENT_LABELS: dict[str, str] = {
    "COI_INTEREST_ADDED": "ADDITIONAL INTEREST ADDED",
    "AI_EXTRACTION": "AI EXTRACTION",
    "BITRIX_PREMIUM_IMPORT": "BITRIX PREMIUM IMPORT",
    "MANUAL_EDIT": "MANUAL EDIT",
}

FIELD_LABELS: dict[str, str] = {
    "carrier_name": "Carrier",
    "underwriter_name": "Underwriter",
    "naic_number": "NAIC",
    "effective_date": "Effective date",
    "expiration_date": "Expiration date",
    "premium": "Premium",
    "premium_amount": "Premium Amount",
    "premium_currency": "Premium Currency",
    "premium_source": "Premium Source",
    "premium_synced_at": "Premium Synced At",
    "premium_match_status": "Premium Match Status",
    "bitrix_deal_id": "Bitrix Deal ID",
    "insured_name": "Insured Name",
    "business_name": "Business Name",
    "insured_address": "Insured Address",
    "insured_city": "City",
    "insured_state_code": "State",
    "insured_zip": "ZIP",
    "financial_responsibility_name": "Financial Responsibility",
    "policy_type": "Policy Type",
    "account_type": "Account Type",
    "document_type": "Document Type",
    "status": "Status",
    "liability_limit": "Coverage — Auto Liability Limit",
    "general_liability_limit": "Coverage — General Liability Limit",
    "cargo_limit": "Coverage — Cargo Limit",
    "cargo_deductible": "Coverage — Cargo Deductible",
    "comp_deductible": "Coverage — Comprehensive Deductible",
    "coll_deductible": "Coverage — Collision Deductible",
    "vehicles": "Vehicles",
    "drivers": "Drivers",
    "coverages": "Coverage",
    "additional_interests": "Additional Interests",
    "extraction_extras": "Extraction Extras",
    "field_confidences": "Field Confidences",
}


def history_field_label(field: str) -> str:
    if field in FIELD_LABELS:
        return FIELD_LABELS[field]
    return field.replace("_", " ").title()


def history_event_label(event_type: str) -> str:
    key = (event_type or "UPDATE").strip()
    if key in EVENT_LABELS:
        return EVENT_LABELS[key]
    return key.replace("_", " ").upper()


def history_raw_value(value: object) -> str:
    if value is None:
        return "Not set"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, (dict, list, tuple)):
        rendered = json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False)
    else:
        rendered = str(value)
    return rendered if len(rendered) <= 1000 else rendered[:997] + "…"


def history_minimal_value(field: str, value: object) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, (list, tuple)):
        if not value:
            return "None"
        if field in COLLECTION_FIELDS:
            lines = [_format_collection_item(field, item) for item in value]
            return "\n".join(line for line in lines if line)
        if all(isinstance(item, (str, int, float, bool)) or item is None for item in value):
            return ", ".join(_scalar_text(item) for item in value)
        return f"{len(value)} items"
    if isinstance(value, dict):
        if not value:
            return "None"
        if field in HIDDEN_IN_MINIMAL or field.endswith("_extras"):
            return f"{len(value)} metadata fields"
        return _format_simple_dict(value)
    if field == "document_type":
        return _format_document_type(value)
    if field in TIMESTAMP_FIELDS:
        return _timestamp_text(value)
    return _scalar_text(value)


def _timestamp_text(value: object) -> str:
    """A stored UTC timestamp (datetime or ISO text) in Eastern time."""
    moment = value
    if isinstance(value, str):
        try:
            moment = datetime.fromisoformat(value.strip())
        except ValueError:
            return _scalar_text(value)
    if isinstance(moment, datetime):
        return business_time.format_datetime(moment)
    return _scalar_text(value)


def history_collection_delta_values(
    field: str, old_value: object, new_value: object
) -> tuple[str, str]:
    """Minimal before/after for collections: only removed / added items."""
    old_items = list(old_value) if isinstance(old_value, (list, tuple)) else []
    new_items = list(new_value) if isinstance(new_value, (list, tuple)) else []
    old_sigs = [_normalize_sig(item) for item in old_items]
    new_sigs = [_normalize_sig(item) for item in new_items]
    old_counts = Counter(old_sigs)
    new_counts = Counter(new_sigs)
    shared = old_counts & new_counts
    removed_sigs = list((old_counts - shared).elements())
    added_sigs = list((new_counts - shared).elements())

    removed_items = _items_for_sigs(old_items, removed_sigs)
    added_items = _items_for_sigs(new_items, added_sigs)

    before = (
        "\n".join(_format_collection_item(field, item) for item in removed_items)
        if removed_items
        else "—"
    )
    after = (
        "\n".join(_format_collection_item(field, item) for item in added_items)
        if added_items
        else "—"
    )
    return before, after


def history_values_equal(field: str, old_value: object, new_value: object) -> bool:
    if hide_in_minimal(field):
        return history_raw_value(old_value) == history_raw_value(new_value)
    if field in COLLECTION_FIELDS:
        old_items = list(old_value) if isinstance(old_value, (list, tuple)) else []
        new_items = list(new_value) if isinstance(new_value, (list, tuple)) else []
        return Counter(_normalize_sig(item) for item in old_items) == Counter(
            _normalize_sig(item) for item in new_items
        )
    return history_minimal_value(field, old_value) == history_minimal_value(field, new_value)


def hide_in_minimal(field: str) -> bool:
    return field in HIDDEN_IN_MINIMAL or field.endswith("_extras")


def format_review_diff_pair(
    field: str, old_value: object, new_value: object
) -> tuple[str, str] | None:
    """History-style before/after text, or None when the field should stay hidden."""
    if hide_in_minimal(field):
        return None
    if field == "additional_interests":
        return _additional_interest_addition_pair(old_value, new_value)
    if field in COLLECTION_FIELDS:
        if history_values_equal(field, old_value, new_value):
            return None
        return history_collection_delta_values(field, old_value, new_value)
    old_minimal = history_minimal_value(field, old_value)
    new_minimal = history_minimal_value(field, new_value)
    if old_minimal == new_minimal:
        return None
    return old_minimal, new_minimal


def review_collection_changes(field: str, old_value: object, new_value: object):
    """Pair unique vehicle/coverage identities; keep ambiguous rows as additions/removals."""
    old_rows = list(old_value or [])
    remaining = list(new_value or [])

    def identity(row):
        values = _pad_sig(row, 11)
        return (values[0], values[3]) if field == "coverages" else values[0]

    old_counts = Counter(identity(row) for row in old_rows)
    new_counts = Counter(identity(row) for row in remaining)
    pairs = []
    for old in old_rows:
        if old in remaining:
            remaining.remove(old)
            continue
        key = identity(old)
        new = next((row for row in remaining if identity(row) == key), None)
        if (
            not key
            or (field == "coverages" and not key[0])
            or old_counts[key] != 1
            or new_counts[key] != 1
        ):
            new = None
        if new is not None:
            remaining.remove(new)
        pairs.append((old, new))
    pairs.extend((None, row) for row in remaining)
    for old, new in pairs:
        row = new if new is not None else old
        if field == "vehicles":
            vin, year, make, model, *_ = _pad_sig(row, 8)
            label = f"{' '.join(part for part in (year, make, model) if part).title()} — VIN {vin.upper() or 'missing'}"
            labels = (
                "VIN",
                "Year",
                "Make",
                "Model",
                "Weight (lb)",
                "Vehicle type",
                "Chassis",
                "Body",
            )
            before, after = [], []
            for name, a, b in zip(labels, _pad_sig(old or [], 8), _pad_sig(new or [], 8)):
                if a != b:
                    before.append(f"{name}: {a or 'Not recorded'}")
                    after.append(f"{name}: {b or 'Will be cleared'}")
            yield (
                label,
                "\n".join(before) if old is not None else "—",
                "\n".join(after) if new is not None else "—",
            )
        else:
            code, _, _, vin, *_ = _pad_sig(row, 11)
            label = (COVERAGE_REGISTRY.get(code) or {}).get("display_name") or code
            label += f" — Vehicle …{vin[-6:].upper()}" if vin else " — Policy-wide"
            before = (
                (_format_collection_item(field, old).partition("\n")[2] or "No amount recorded")
                if old is not None
                else "—"
            )
            after = (
                (_format_collection_item(field, new).partition("\n")[2] or "No amount recorded")
                if new is not None
                else "—"
            )
            yield label, before, after


def _additional_interest_addition_pair(
    old_value: object, new_value: object
) -> tuple[str, str] | None:
    """Review diffs show additional-interest additions only; removals are not extraction facts."""
    old_items = list(old_value) if isinstance(old_value, (list, tuple)) else []
    new_items = list(new_value) if isinstance(new_value, (list, tuple)) else []
    old_counts = Counter(_normalize_sig(item) for item in old_items)
    new_counts = Counter(_normalize_sig(item) for item in new_items)
    added_sigs = list((new_counts - old_counts).elements())
    if not added_sigs:
        return None
    added_items = _items_for_sigs(new_items, added_sigs)
    after = "\n\n".join(
        line
        for item in added_items
        if (line := _format_collection_item("additional_interests", item))
    )
    if not after:
        return None
    return "—", after


def _normalize_sig(item: Any) -> tuple:
    if isinstance(item, tuple):
        return tuple("" if part is None else str(part) for part in item)
    if isinstance(item, list):
        return tuple("" if part is None else str(part) for part in item)
    if isinstance(item, dict):
        return tuple(sorted((str(k), "" if v is None else str(v)) for k, v in item.items()))
    return ("" if item is None else str(item),)


def _items_for_sigs(items: list[Any], target_sigs: list[tuple]) -> list[Any]:
    remaining = Counter(target_sigs)
    matched: list[Any] = []
    for item in items:
        sig = _normalize_sig(item)
        if remaining[sig] > 0:
            matched.append(item)
            remaining[sig] -= 1
    return matched


def _scalar_text(value: object) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    text = str(value).strip()
    if not text:
        return "—"
    return text if len(text) <= 240 else text[:237] + "…"


def _pad_sig(sig: tuple | list, size: int) -> tuple[str, ...]:
    values = [str(part) if part is not None else "" for part in list(sig)[:size]]
    if len(values) < size:
        values.extend([""] * (size - len(values)))
    return tuple(values)


def _format_collection_item(field: str, item: Any) -> str:
    if isinstance(item, (list, tuple)):
        if field == "vehicles":
            return _format_vehicle_sig(item)
        if field == "drivers":
            return _format_driver_sig(item)
        if field == "coverages":
            return _format_coverage_sig(item)
        if field == "additional_interests":
            return _format_interest_sig(item)
        return ", ".join(_scalar_text(part) for part in item if _scalar_text(part) != "—") or "—"
    if isinstance(item, dict):
        if field == "vehicles":
            label = format_vehicle_label(item)
            vin = item.get("vin")
            if vin and str(vin) not in label:
                label = f"{label} VIN:{vin}"
            return label
        if field == "drivers":
            return _format_driver_sig(
                (item.get("full_name"), item.get("license_number"), item.get("is_excluded"))
            )
        if field == "additional_interests":
            return _format_interest_sig(
                (item.get("name"), item.get("address"), item.get("interest_type"))
            )
        if field == "coverages":
            return _format_coverage_record(item)
    return _scalar_text(item)


def _format_vehicle_sig(sig: tuple | list) -> str:
    vin, year, make, model, gvw, vtype, chassis, body = _pad_sig(sig, 8)
    label = format_vehicle_label(
        {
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
    )
    # Include full VIN for traceability so history remains searchable without Raw JSON
    if vin and vin not in label:
        label = f"{label} VIN:{vin}"
    extras: list[str] = []
    if gvw:
        extras.append(f"GVW {gvw}")
    if chassis:
        extras.append(chassis)
    if body:
        extras.append(body)
    if extras:
        label = f"{label} · {', '.join(extras)}"
    return label


def _format_driver_sig(sig: tuple | list) -> str:
    name, license_number, is_excluded = _pad_sig(sig, 3)
    label = name or "Driver"
    if str(is_excluded).strip().lower() in {"true", "1", "yes"}:
        label = f"{label} (excluded)"
    if license_number:
        label = f"{label} — {license_number}"
    return label


def _format_interest_sig(sig: tuple | list) -> str:
    name, address, interest_type = _pad_sig(sig, 3)
    lines: list[str] = []
    if name:
        lines.append(_pretty_title(name))
    if interest_type:
        lines.append(_pretty_title(interest_type.replace("_", " ")))
    if address:
        lines.extend(_pretty_address_lines(address))
    return "\n".join(lines) if lines else "Additional interest"


def _format_document_type(value: object) -> str:
    text = _scalar_text(value)
    if text.lower() in {"—", "none", "null", "nan"}:
        return "—"
    cleaned = text.replace("_", " ").strip()
    if not cleaned:
        return "—"
    if cleaned.islower() or cleaned.isupper():
        return cleaned.title()
    return cleaned


def _pretty_title(text: str) -> str:
    abbreviations = {
        "inc": "Inc",
        "llc": "LLC",
        "ltd": "Ltd",
        "lp": "LP",
        "llp": "LLP",
        "dba": "DBA",
        "co": "Co",
        "naic": "NAIC",
    }
    words: list[str] = []
    for index, word in enumerate(text.replace("_", " ").split()):
        key = word.lower().rstrip(".")
        if key in abbreviations:
            suffix = "." if word.endswith(".") else ""
            words.append(abbreviations[key] + suffix)
            continue
        if len(word) == 2 and word.isalpha() and index > 0:
            words.append(word.upper())
            continue
        if re.fullmatch(r"\d+(st|nd|rd|th)", word, flags=re.IGNORECASE):
            words.append(word[:-2] + word[-2:].lower())
            continue
        if word.islower() or word.isupper():
            words.append(word.title())
            continue
        words.append(word)
    return " ".join(words)


def _pretty_address_lines(address: str) -> list[str]:
    compact = " ".join(address.replace("\r", "\n").replace("\n", ", ").split())
    parts = [part.strip(" ,") for part in compact.split(",") if part.strip(" ,")]
    if len(parts) >= 2:
        street = _pretty_title(parts[0])
        locality = ", ".join(_pretty_address_locality(part) for part in parts[1:])
        return [street, locality]
    return [_pretty_title(compact)] if compact else []


def _pretty_address_locality(text: str) -> str:
    words: list[str] = []
    for word in text.split():
        if len(word) == 2 and word.isalpha():
            words.append(word.upper())
            continue
        if word.isdigit() or (len(word) >= 5 and word[:5].isdigit()):
            words.append(word)
            continue
        words.append(_pretty_title(word))
    return " ".join(words)


def _format_coverage_sig(sig: tuple | list) -> str:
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
    return _format_coverage_record(
        {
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
    )


def _format_coverage_record(cov: dict[str, Any]) -> str:
    code = cov.get("coverage_code") or cov.get("type") or "Coverage"
    label = cov.get("type") or cov.get("display_name")
    if not label and cov.get("coverage_code"):
        reg = COVERAGE_REGISTRY.get(str(cov["coverage_code"])) or {}
        label = reg.get("display_name") or reg.get("label") or code
    # Humanize: Title Case and clean slashes
    raw_label = str(label or code)
    # Turn "comprehensive / otc" -> "Comprehensive" and keep code as badge
    human_label = raw_label.split("/")[0].strip().title()
    if not human_label:
        human_label = str(code).upper()
    vin = cov.get("vehicle_vin")
    vin_line = ""
    if vin:
        vin_text = str(vin).strip()
        short = vin_text[-6:].upper() if len(vin_text) >= 6 else vin_text.upper()
        vin_line = f"Vehicle …{short}"
    # Build deductible / limit lines human readable
    lines: list[str] = (
        [f"{human_label} ({str(code).upper()})"]
        if str(code).lower() not in human_label.lower()
        else [human_label]
    )
    if vin_line:
        lines.append(vin_line)
    deductible = (
        format_deductible(cov.get("deductible")) if cov.get("deductible") is not None else ""
    )
    if deductible:
        lines.append(f"Deductible {deductible}")
    limit = format_coverage_limit(cov)
    if limit and limit != "N/A":
        # Avoid duplicating deductible already shown
        if deductible and deductible in limit:
            pass
        else:
            lines.append(limit)
    descriptor = cov.get("limit_descriptor") or cov.get("descriptor")
    if descriptor and str(descriptor).strip():
        lines.append(str(descriptor).strip())
    return "\n".join(lines)


def _format_simple_dict(value: dict[str, Any]) -> str:
    items = []
    for key, item in list(value.items())[:6]:
        items.append(f"{history_field_label(str(key))}: {_scalar_text(item)}")
    if len(value) > 6:
        items.append(f"… +{len(value) - 6} more")
    return "\n".join(items)


def _parse_int(value: str) -> int | None:
    if not value or not str(value).strip().isdigit():
        return None
    return int(value)
