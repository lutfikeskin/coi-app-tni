"""Parse and validate policy collection editor payloads for web writes.

Insurance rules for vehicles, drivers, coverages, and additional interests live here
so FastAPI routes and presenters do not own ontology/VIN/limit validation.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from policyextract._util.vehicle import normalize_vin, parse_gvw_pounds, parse_vehicle_year
from policyextract.ontology.normalization import parse_ingestion_amount
from policyextract.ontology.registry import (
    COVERAGE_REASON_DEDUCTIBLE_REQUIRED,
    COVERAGE_REGISTRY,
    validate_coverage,
)

VEHICLE_FIELDS = frozenset({"year", "make", "model", "vin", "gvw", "type", "chassis", "body"})
DRIVER_FIELDS = frozenset({"full_name", "license_number", "is_excluded"})
COVERAGE_FIELDS = frozenset(
    {
        "coverage_code",
        "vehicle_vin",
        "per_person",
        "per_accident",
        "per_occurrence",
        "combined_single_limit",
        "aggregate",
        "deductible",
        "limit_descriptor",
    }
)
COVERAGE_LIMIT_FIELDS = (
    "per_person",
    "per_accident",
    "per_occurrence",
    "combined_single_limit",
    "aggregate",
)
INTEREST_FIELDS = frozenset({"name", "address", "interest_type"})
INTEREST_TYPES = frozenset(
    {"Certificate Holder", "Additional Insured", "Loss Payee", "Lienholder", "Other"}
)
MAX_COLLECTION_ROWS = 50


@dataclass(frozen=True)
class CollectionParseResult:
    drafts: list[dict[str, str]]
    normalized: list[dict[str, Any]]
    errors: dict[int, dict[str, str]]
    collection_error: str | None


COLLECTION_KINDS = ("vehicles", "drivers", "coverages", "interests")
_FIELDS_BY_KIND = {
    "vehicles": VEHICLE_FIELDS,
    "drivers": DRIVER_FIELDS,
    "coverages": COVERAGE_FIELDS,
    "interests": INTEREST_FIELDS,
}
_TRUTHY = frozenset({"1", "true", "on", "yes"})


def form_items(form: Any) -> list[tuple[str, str]]:
    """Normalize Starlette FormData / mapping into (key, value) pairs."""
    if hasattr(form, "multi_items"):
        return [(str(key), str(value)) for key, value in form.multi_items()]
    if isinstance(form, Mapping):
        return [(str(key), str(value)) for key, value in form.items()]
    raise TypeError("form must provide multi_items() or Mapping items")


def _cell_to_form_text(kind: str, field: str, value: Any) -> str:
    if value is None:
        return ""
    if kind == "drivers" and field == "is_excluded":
        if isinstance(value, bool):
            return "1" if value else ""
        return "1" if str(value).strip().lower() in _TRUTHY else ""
    return str(value).strip()


def records_to_form_items(
    kind: str,
    records: Sequence[Mapping[str, Any]],
) -> list[tuple[str, str]]:
    """Turn editor records into the prefixed pairs both presentations already post."""
    fields = _FIELDS_BY_KIND.get(kind)
    if fields is None:
        raise ValueError(f"Unknown collection kind: {kind}")
    items: list[tuple[str, str]] = []
    for index, record in enumerate(records):
        if not isinstance(record, Mapping):
            continue
        for field in fields:
            items.append(
                (f"{kind}.{index}.{field}", _cell_to_form_text(kind, field, record.get(field)))
            )
    return items


def parse_named_collections(
    items: list[tuple[str, str]],
    *,
    kinds: Iterable[str] | None = None,
) -> dict[str, CollectionParseResult]:
    """Parse one or more named collections from the same prefixed form items."""
    if kinds is None:
        present: list[str] = []
        joined_keys = {key for key, _ in items}
        for kind in COLLECTION_KINDS:
            prefix = f"{kind}."
            if any(key.startswith(prefix) for key in joined_keys):
                present.append(kind)
        requested = tuple(present)
    else:
        requested = tuple(kinds)
        unknown = [kind for kind in requested if kind not in _FIELDS_BY_KIND]
        if unknown:
            raise ValueError(f"Unknown collection kind: {unknown[0]}")

    parsed: dict[str, CollectionParseResult] = {}
    if "vehicles" in requested:
        parsed["vehicles"] = parse_vehicle_rows(items)
    if "drivers" in requested:
        parsed["drivers"] = parse_driver_rows(items)
    if "coverages" in requested:
        if "vehicles" in parsed:
            eligible = eligible_coverage_vins(
                row.get("vin") for row in parsed["vehicles"].normalized
            )
        else:
            eligible = eligible_coverage_vins(
                value
                for key, value in items
                if key.startswith("vehicles.") and key.endswith(".vin")
            )
        parsed["coverages"] = parse_coverage_rows(items, eligible_vins=eligible)
    if "interests" in requested:
        parsed["interests"] = parse_interest_rows(items)
    return parsed


def coverage_code_options() -> tuple[tuple[str, str], ...]:
    """Canonical coverage dropdown options for presenters (label only)."""
    return tuple(
        (code, str(meta["display_name"])) for code, meta in sorted(COVERAGE_REGISTRY.items())
    )


def interest_type_options() -> tuple[str, ...]:
    return (
        "Certificate Holder",
        "Additional Insured",
        "Loss Payee",
        "Lienholder",
        "Other",
    )


def eligible_coverage_vins(vehicle_vins: Iterable[str | None]) -> set[str]:
    counts: dict[str, int] = {}
    for raw in vehicle_vins:
        vin = normalize_vin(raw)
        if vin:
            counts[vin] = counts.get(vin, 0) + 1
    return {vin for vin, count in counts.items() if count == 1}


def eligible_vehicle_options(
    vehicles: Sequence[Any],
) -> tuple[tuple[str, str], ...]:
    """Unique-VIN vehicle options for coverage editors: (vin, label)."""
    vin_counts: dict[str, int] = {}
    vehicles_by_vin: dict[str, str] = {}
    for vehicle in vehicles:
        vin = normalize_vin(getattr(vehicle, "vin", None))
        if not vin:
            continue
        vin_counts[vin] = vin_counts.get(vin, 0) + 1
        year = getattr(vehicle, "year", None)
        make = getattr(vehicle, "make", None) or ""
        model = getattr(vehicle, "model", None) or ""
        vehicles_by_vin[vin] = " ".join(
            part for part in (str(year or ""), make, model, vin) if part
        )
    return tuple(
        (vin, label) for vin, label in sorted(vehicles_by_vin.items()) if vin_counts[vin] == 1
    )


def coverage_edit_blocker(
    *,
    coverages: Sequence[Any],
    vehicle_vins: Iterable[str | None],
) -> str | None:
    eligible = eligible_coverage_vins(vehicle_vins)
    for coverage in coverages:
        code = getattr(coverage, "code", None) or getattr(coverage, "coverage_code", None)
        if code not in COVERAGE_REGISTRY:
            return (
                "A legacy coverage uses an unknown ontology code. "
                "Normalize it before editing coverages here."
            )
        vehicle_vin = getattr(coverage, "vehicle_vin", None)
        if vehicle_vin and normalize_vin(vehicle_vin) not in eligible:
            return (
                "A vehicle-specific coverage cannot be matched to one canonical VIN. "
                "Correct vehicle VINs first."
            )
    return None


def _group_prefixed_rows(
    items: Iterable[tuple[str, str]],
    *,
    prefix: str,
    allowed_fields: frozenset[str],
    structure_error: str,
    index_error: str,
    duplicate_field_error: str,
    too_many_error: str,
) -> tuple[dict[int, dict[str, str]], str | None]:
    grouped: dict[int, dict[str, str]] = {}
    collection_error = None
    token = f"{prefix}."
    for key, value in items:
        if not key.startswith(token):
            continue
        parts = key.split(".")
        if len(parts) != 3 or not parts[1].isdigit() or parts[2] not in allowed_fields:
            collection_error = structure_error
            continue
        index = int(parts[1])
        if index > 9999:
            collection_error = index_error
            continue
        row = grouped.setdefault(index, {})
        if parts[2] in row:
            collection_error = duplicate_field_error
            continue
        row[parts[2]] = value
    if len(grouped) > MAX_COLLECTION_ROWS:
        collection_error = too_many_error
    return grouped, collection_error


def parse_vehicle_rows(items: Iterable[tuple[str, str]]) -> CollectionParseResult:
    grouped, collection_error = _group_prefixed_rows(
        items,
        prefix="vehicles",
        allowed_fields=VEHICLE_FIELDS,
        structure_error="The vehicle form structure is invalid.",
        index_error="The vehicle row index is invalid.",
        duplicate_field_error="A vehicle field was submitted more than once.",
        too_many_error="A policy can contain at most 50 vehicles in this editor.",
    )
    drafts: list[dict[str, str]] = []
    normalized: list[dict[str, Any]] = []
    errors: dict[int, dict[str, str]] = {}
    for output_index, source_index in enumerate(sorted(grouped)):
        raw = {field: grouped[source_index].get(field, "").strip() for field in VEHICLE_FIELDS}
        if not any(raw.values()):
            continue
        drafts.append(raw)
        row_errors: dict[str, str] = {}
        year = parse_vehicle_year(raw["year"])
        if raw["year"] and year is None:
            row_errors["year"] = "Enter a valid model year."
        gvw = parse_gvw_pounds(raw["gvw"])
        if raw["gvw"] and gvw is None:
            row_errors["gvw"] = "Enter a GVW between 500 and 100,000 pounds."
        for field in ("make", "model", "vin", "type", "chassis", "body"):
            if len(raw[field]) > 255:
                row_errors[field] = "Must be 255 characters or fewer."
        vin_text = raw["vin"].upper()
        vin = normalize_vin(vin_text) or (vin_text or None)
        normalized.append(
            {
                "year": year,
                "make": raw["make"] or None,
                "model": raw["model"] or None,
                "vin": vin,
                "gvw": gvw,
                "type": raw["type"] or None,
                "chassis": raw["chassis"] or None,
                "body": raw["body"] or None,
            }
        )
        if row_errors:
            errors[output_index] = row_errors
    return CollectionParseResult(drafts, normalized, errors, collection_error)


def parse_driver_rows(items: Iterable[tuple[str, str]]) -> CollectionParseResult:
    grouped, collection_error = _group_prefixed_rows(
        items,
        prefix="drivers",
        allowed_fields=DRIVER_FIELDS,
        structure_error="The driver form structure is invalid.",
        index_error="The driver row index is invalid.",
        duplicate_field_error="A driver field was submitted more than once.",
        too_many_error="A policy can contain at most 50 drivers in this editor.",
    )
    drafts: list[dict[str, str]] = []
    normalized: list[dict[str, Any]] = []
    errors: dict[int, dict[str, str]] = {}
    for output_index, source_index in enumerate(sorted(grouped)):
        source = grouped[source_index]
        raw = {
            "full_name": source.get("full_name", "").strip(),
            "license_number": source.get("license_number", "").strip(),
            "is_excluded": "1" if source.get("is_excluded") in {"1", "true", "on", "yes"} else "",
        }
        if not any(raw.values()):
            continue
        drafts.append(raw)
        row_errors: dict[str, str] = {}
        if not raw["full_name"]:
            row_errors["full_name"] = "Full name is required for a populated driver row."
        if len(raw["full_name"]) > 255:
            row_errors["full_name"] = "Must be 255 characters or fewer."
        if len(raw["license_number"]) > 100:
            row_errors["license_number"] = "Must be 100 characters or fewer."
        normalized.append(
            {
                "full_name": raw["full_name"] or None,
                "license_number": raw["license_number"] or None,
                "is_excluded": bool(raw["is_excluded"]),
            }
        )
        if row_errors:
            errors[output_index] = row_errors
    return CollectionParseResult(drafts, normalized, errors, collection_error)


def parse_coverage_rows(
    items: Iterable[tuple[str, str]],
    *,
    eligible_vins: set[str],
    as_printed: bool = False,
) -> CollectionParseResult:
    """Parse coverage rows for a policy or, ``as_printed``, for a record of a document.

    A document can list a coverage without its deductible, or twice without
    naming the vehicles. A policy can not.
    """
    grouped, collection_error = _group_prefixed_rows(
        items,
        prefix="coverages",
        allowed_fields=COVERAGE_FIELDS,
        structure_error="The coverage form structure is invalid.",
        index_error="The coverage row index is invalid.",
        duplicate_field_error="A coverage field was submitted more than once.",
        too_many_error="A policy can contain at most 50 coverages in this editor.",
    )
    drafts: list[dict[str, str]] = []
    normalized: list[dict[str, Any]] = []
    errors: dict[int, dict[str, str]] = {}
    identities: set[tuple[str, str]] = set()
    for output_index, source_index in enumerate(sorted(grouped)):
        raw = {field: grouped[source_index].get(field, "").strip() for field in COVERAGE_FIELDS}
        if not any(raw.values()):
            continue
        drafts.append(raw)
        row_errors: dict[str, str] = {}
        code = raw["coverage_code"]
        registry = COVERAGE_REGISTRY.get(code)
        if registry is None:
            row_errors["coverage_code"] = "Select a canonical coverage."
        vehicle_vin = normalize_vin(raw["vehicle_vin"]) if raw["vehicle_vin"] else None
        if raw["vehicle_vin"] and vehicle_vin not in eligible_vins:
            row_errors["vehicle_vin"] = "Select one of this policy's uniquely identified vehicles."
        parsed: dict[str, int | None] = {}
        for field in (*COVERAGE_LIMIT_FIELDS, "deductible"):
            text = raw[field]
            try:
                value = parse_ingestion_amount(text)
            except ValueError as exc:
                value = None
                row_errors[field] = str(exc)
            parsed[field] = value
        if len(raw["limit_descriptor"]) > 255:
            row_errors["limit_descriptor"] = "Must be 255 characters or fewer."
        if registry is not None:
            coverage = {
                "coverage_code": code,
                "type": registry["display_name"],
                "display_name": registry["display_name"],
                "family": registry["family"],
                "limit_structure": registry["limit_structure"],
                "limits": {field: parsed[field] for field in COVERAGE_LIMIT_FIELDS},
                "deductible": parsed["deductible"],
                "limit_descriptor": raw["limit_descriptor"] or None,
                "vehicle_vin": vehicle_vin,
            }
            check = validate_coverage(coverage)
            valid, validation_message = check
            if as_printed and check.reason_code == COVERAGE_REASON_DEDUCTIBLE_REQUIRED:
                valid = True
            if not valid and not row_errors:
                row_errors["coverage_code"] = str(validation_message)
            normalized.append(coverage)
            identity = (code, vehicle_vin or "")
            if identity in identities and not as_printed:
                row_errors["coverage_code"] = "Duplicate coverage for the same vehicle association."
            identities.add(identity)
        else:
            normalized.append({})
        if row_errors:
            errors[output_index] = row_errors
    return CollectionParseResult(drafts, normalized, errors, collection_error)


def parse_interest_rows(items: Iterable[tuple[str, str]]) -> CollectionParseResult:
    grouped, collection_error = _group_prefixed_rows(
        items,
        prefix="interests",
        allowed_fields=INTEREST_FIELDS,
        structure_error="The additional-interest form structure is invalid.",
        index_error="The additional-interest row index is invalid.",
        duplicate_field_error="An additional-interest field was submitted more than once.",
        too_many_error="A policy can contain at most 50 additional interests in this editor.",
    )
    drafts: list[dict[str, str]] = []
    normalized: list[dict[str, Any]] = []
    errors: dict[int, dict[str, str]] = {}
    identities: set[tuple[str, str, str]] = set()
    for output_index, source_index in enumerate(sorted(grouped)):
        raw = {field: grouped[source_index].get(field, "").strip() for field in INTEREST_FIELDS}
        if not any(raw.values()):
            continue
        drafts.append(raw)
        row_errors: dict[str, str] = {}
        if not raw["name"]:
            row_errors["name"] = "Name is required for a populated interest row."
        if len(raw["name"]) > 255:
            row_errors["name"] = "Must be 255 characters or fewer."
        if len(raw["address"]) > 500:
            row_errors["address"] = "Must be 500 characters or fewer."
        if raw["interest_type"] and raw["interest_type"] not in INTEREST_TYPES:
            row_errors["interest_type"] = "Select a supported interest type."
        identity = (
            raw["name"].casefold(),
            raw["interest_type"].casefold(),
            raw["address"].casefold(),
        )
        if identity in identities:
            row_errors["name"] = "Duplicate additional-interest row."
        identities.add(identity)
        normalized.append(
            {
                "name": raw["name"] or None,
                "address": raw["address"] or None,
                "interest_type": raw["interest_type"] or None,
            }
        )
        if row_errors:
            errors[output_index] = row_errors
    return CollectionParseResult(drafts, normalized, errors, collection_error)
