"""Provider-free deterministic validators for assembled Personal Auto data."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date, datetime
from typing import Any

from policyextract._util.naic import normalize_naic
from policyextract._util.vehicle import normalize_vin, parse_vehicle_year
from policyextract.ontology.registry import COVERAGE_REGISTRY, is_coverage_allowed_for_policy_type

from .result import ValidationFinding, ValidationResult

# Static, privacy-safe messages (never echo policy numbers, VINs, names, or text).
_MISSING_POLICY_NUMBER = "Required policy identifier is missing."
_MISSING_EFFECTIVE_DATE = "Required policy effective date is missing."
_MISSING_EXPIRATION_DATE = "Required policy expiration date is missing."
_MISSING_INSURED_NAME = "Required named insured is missing."
_MISSING_CARRIER_NAME = "Required carrier name is missing."
_INVALID_DATE_RANGE = "Effective date must precede expiration date."
_INVALID_DATE_FORMAT = "Policy date must be a valid calendar date."
_INVALID_VIN = (
    "Check this VIN against the document. Enter 17 letters and numbers; "
    "VINs cannot contain I, O, or Q."
)
_INVALID_NAIC = "NAIC number must be a five-digit code."
_INVALID_COVERAGE_CODE = "Coverage code is unknown to the coverage registry."
_DISALLOWED_COVERAGE_CODE = (
    "This coverage is not supported for Personal Auto. "
    "Check the coverage selection against the document."
)
_COVERAGE_FAMILY_MISMATCH = "Coverage family does not match the coverage registry."
_LIMIT_STRUCTURE_MISMATCH = "Coverage limit structure does not match the coverage registry."
_DISALLOWED_LIMIT_KEY = "Coverage contains a limit field disallowed by the registry."
_INVALID_LIMIT = "Coverage limit must be a non-negative integer."
_INVALID_DEDUCTIBLE = "Coverage deductible must be a non-negative integer."
_REQUIRED_DEDUCTIBLE = "A deductible is required for this coverage."
_BROKEN_VEHICLE_REFERENCE = (
    "Coverage vehicle reference does not resolve to a valid extracted vehicle VIN."
)
_DUPLICATE_VIN = "Vehicle VIN is duplicated in the extracted schedule."
_DUPLICATE_COVERAGE = "Coverage identity is duplicated in the extracted coverages."
_PRODUCT_MISMATCH = "User-selected and model-classified policy products disagree."

_NULLISH_TEXT = {"", "NULL", "NONE", "N/A", "NA", "NAN", "-"}
_LIMIT_KEYS = frozenset(
    {"per_person", "per_accident", "per_occurrence", "combined_single_limit", "aggregate"}
)
_REQUIRED_POLICY_DOCUMENTS = frozenset(
    {
        "declarations_page",
        "renewal_declarations",
        "certificate_of_insurance",
        "memorandum",
        "endorsement",
    }
)
# Model years before 1981 predate the 17-character VIN standard (49 CFR 565),
# so their printed identifiers are irregular and cannot be corrected.
_FIRST_STANDARD_VIN_MODEL_YEAR = 1981


def _is_present(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return value.strip().upper() not in _NULLISH_TEXT
    return True


def _as_dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list:
    return value if isinstance(value, list) else []


def _classification(result: Mapping[str, Any], context: Any) -> dict:
    value = result.get("classification")
    if isinstance(value, dict):
        return value
    context_value = getattr(context, "classification", None)
    return context_value if isinstance(context_value, dict) else {}


def _document_type(result: Mapping[str, Any], context: Any) -> str:
    classification = _classification(result, context)
    value = classification.get("document_type")
    if _is_present(value):
        return str(value)
    policy = _as_dict(result.get("policy"))
    if _is_present(policy.get("document_type")):
        return str(policy.get("document_type"))
    source = result.get("policy_data_source")
    if source == "endorsement_summary":
        return "endorsement"
    if source == "coi_summary":
        return "certificate_of_insurance"
    if isinstance(result.get("policy"), Mapping):
        return "declarations_page"
    return "unknown"


def _policy_views(result: Mapping[str, Any], document_type: str) -> list[tuple[str, str, dict]]:
    if (
        document_type in {"certificate_of_insurance", "memorandum"}
        or result.get("policy_data_source") == "coi_summary"
    ):
        summary = _as_dict(result.get("coi_summary"))
        rows = summary.get("policies")
        if isinstance(rows, list) and rows:
            return [
                (
                    f"coi_summary.policies[{index}]",
                    f"policy[{index}]",
                    row if isinstance(row, dict) else {},
                )
                for index, row in enumerate(rows)
            ]
        return [("policy", "policy[0]", _as_dict(result.get("policy")))]

    if document_type == "endorsement" or result.get("policy_data_source") == "endorsement_summary":
        return [("endorsement", "endorsement[0]", _as_dict(result.get("endorsement")))]

    return [("policy", "policy[0]", _as_dict(result.get("policy")))]


def _parse_supported_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or text.upper() in _NULLISH_TEXT:
        return None
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m-%d-%Y", "%Y/%m/%d", "%m/%d/%y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text).date()
    except ValueError:
        return None


def _finding(
    code: str,
    field_path: str,
    entity_key: str,
    message: str,
    *,
    severity: str = "ERROR",
) -> ValidationFinding:
    return ValidationFinding(
        severity=severity,
        code=code,
        field_path=field_path,
        entity_key=entity_key,
        message=message,
    )


def _coi_fallback_insured_name(result: Mapping[str, Any]) -> Any:
    policy = _as_dict(result.get("policy"))
    if _is_present(policy.get("insured_name")):
        return policy.get("insured_name")
    coi_insured = _as_dict(_as_dict(result.get("coi_summary")).get("insured"))
    return coi_insured.get("name")


def _validate_required_core_fields(
    result: Mapping[str, Any], context: Any, findings: list[ValidationFinding]
) -> None:
    document_type = _document_type(result, context)
    if document_type not in _REQUIRED_POLICY_DOCUMENTS:
        return
    is_coi = (
        document_type in {"certificate_of_insurance", "memorandum"}
        or result.get("policy_data_source") == "coi_summary"
    )
    for section_path, entity_key, section in _policy_views(result, document_type):
        if document_type == "endorsement":
            if not _is_present(section.get("parent_policy_number")):
                findings.append(
                    _finding(
                        "MISSING_POLICY_NUMBER",
                        f"{section_path}.parent_policy_number",
                        entity_key,
                        _MISSING_POLICY_NUMBER,
                    )
                )
            if not _is_present(section.get("effective_date")):
                findings.append(
                    _finding(
                        "MISSING_EFFECTIVE_DATE",
                        f"{section_path}.effective_date",
                        entity_key,
                        _MISSING_EFFECTIVE_DATE,
                    )
                )
            continue

        if not _is_present(section.get("policy_number")):
            findings.append(
                _finding(
                    "MISSING_POLICY_NUMBER",
                    f"{section_path}.policy_number",
                    entity_key,
                    _MISSING_POLICY_NUMBER,
                )
            )
        if not _is_present(section.get("effective_date")):
            findings.append(
                _finding(
                    "MISSING_EFFECTIVE_DATE",
                    f"{section_path}.effective_date",
                    entity_key,
                    _MISSING_EFFECTIVE_DATE,
                )
            )
        if not _is_present(section.get("expiration_date")):
            findings.append(
                _finding(
                    "MISSING_EXPIRATION_DATE",
                    f"{section_path}.expiration_date",
                    entity_key,
                    _MISSING_EXPIRATION_DATE,
                    severity="WARNING",
                )
            )
        insured_val = section.get("insured_name")
        if not _is_present(insured_val) and is_coi:
            insured_val = _coi_fallback_insured_name(result)
        if not _is_present(insured_val):
            findings.append(
                _finding(
                    "MISSING_INSURED_NAME",
                    f"{section_path}.insured_name",
                    entity_key,
                    _MISSING_INSURED_NAME,
                    severity="WARNING",
                )
            )
        if not _is_present(section.get("carrier_name")):
            findings.append(
                _finding(
                    "MISSING_CARRIER_NAME",
                    f"{section_path}.carrier_name",
                    entity_key,
                    _MISSING_CARRIER_NAME,
                    severity="WARNING",
                )
            )


def _validate_date_ranges(
    result: Mapping[str, Any], context: Any, findings: list[ValidationFinding]
) -> None:
    document_type = _document_type(result, context)
    if document_type == "endorsement":
        for section_path, entity_key, section in _policy_views(result, document_type):
            raw_eff = section.get("effective_date")
            if _is_present(raw_eff) and _parse_supported_date(raw_eff) is None:
                findings.append(
                    _finding(
                        "INVALID_DATE_RANGE",
                        f"{section_path}.effective_date",
                        entity_key,
                        _INVALID_DATE_FORMAT,
                    )
                )
        return
    for section_path, entity_key, section in _policy_views(result, document_type):
        raw_eff = section.get("effective_date")
        raw_exp = section.get("expiration_date")
        effective = _parse_supported_date(raw_eff)
        expiration = _parse_supported_date(raw_exp)
        if _is_present(raw_eff) and effective is None:
            findings.append(
                _finding(
                    "INVALID_DATE_RANGE",
                    f"{section_path}.effective_date",
                    entity_key,
                    _INVALID_DATE_FORMAT,
                )
            )
        if _is_present(raw_exp) and expiration is None:
            findings.append(
                _finding(
                    "INVALID_DATE_RANGE",
                    f"{section_path}.expiration_date",
                    entity_key,
                    _INVALID_DATE_FORMAT,
                )
            )
        if effective is not None and expiration is not None and effective >= expiration:
            findings.append(
                _finding(
                    "INVALID_DATE_RANGE",
                    f"{section_path}.effective_date",
                    entity_key,
                    _INVALID_DATE_RANGE,
                )
            )


def _legacy_vin_key(value: Any) -> str:
    return str(value).strip().upper()


def _is_pre_standard_vin_vehicle(row: Mapping[str, Any]) -> bool:
    year = parse_vehicle_year(row.get("year"))
    return year is not None and year < _FIRST_STANDARD_VIN_MODEL_YEAR


def _validate_vehicles(result: Mapping[str, Any], findings: list[ValidationFinding]) -> set[str]:
    """Flag invalid VINs and return the identifiers coverages may reference.

    A pre-1981 vehicle's non-standard VIN is a WARNING (REVIEW), not an ERROR,
    and stays referenceable by its coverages; every other invalid VIN is an
    ERROR.
    """
    valid_vins: set[str] = set()
    for index, vehicle in enumerate(_as_list(result.get("vehicles"))):
        row = vehicle if isinstance(vehicle, dict) else {}
        raw_vin = row.get("vin")
        normalized = normalize_vin(raw_vin) if _is_present(raw_vin) else None
        if _is_present(raw_vin) and normalized is None:
            pre_standard = _is_pre_standard_vin_vehicle(row)
            findings.append(
                _finding(
                    "INVALID_VIN",
                    f"vehicles[{index}].vin",
                    f"vehicle[{index}]",
                    _INVALID_VIN,
                    severity="WARNING" if pre_standard else "ERROR",
                )
            )
            if pre_standard:
                valid_vins.add(_legacy_vin_key(raw_vin))
        if normalized is not None:
            valid_vins.add(normalized)
    return valid_vins


def _policy_sections_for_naic(
    result: Mapping[str, Any], context: Any
) -> Iterable[tuple[str, str, dict]]:
    document_type = _document_type(result, context)
    if document_type == "endorsement":
        return ()
    return _policy_views(result, document_type)


def _validate_naic(
    result: Mapping[str, Any], context: Any, findings: list[ValidationFinding]
) -> None:
    for section_path, entity_key, section in _policy_sections_for_naic(result, context):
        value = section.get("naic_number")
        if _is_present(value) and normalize_naic(value) is None:
            findings.append(
                _finding(
                    "INVALID_NAIC",
                    f"{section_path}.naic_number",
                    entity_key,
                    _INVALID_NAIC,
                )
            )


def _validate_limit_value(
    value: Any,
    field_path: str,
    entity_key: str,
    findings: list[ValidationFinding],
    *,
    deductible: bool = False,
) -> None:
    if not _is_present(value):
        return
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        findings.append(
            _finding(
                "INVALID_DEDUCTIBLE" if deductible else "INVALID_LIMIT",
                field_path,
                entity_key,
                _INVALID_DEDUCTIBLE if deductible else _INVALID_LIMIT,
            )
        )


def _rejected_coverage_finding(index: int, entry: Any, findings: list[ValidationFinding]) -> None:
    row = entry if isinstance(entry, dict) else {}
    if row.get("resolved_by_verification") is True:
        return
    reason = str(row.get("reason") or "").lower()
    field_path = f"extraction_audit.rejected_coverages[{index}]"
    entity_key = f"rejected_coverage[{index}]"
    if "not_allowed_for_policy_type" in reason:
        code = row.get("coverage_code")
        if not isinstance(code, str) or code not in COVERAGE_REGISTRY:
            findings.append(
                _finding(
                    "INVALID_COVERAGE_CODE",
                    f"{field_path}.coverage_code",
                    entity_key,
                    _INVALID_COVERAGE_CODE,
                )
            )
        else:
            findings.append(
                _finding(
                    "DISALLOWED_COVERAGE_CODE",
                    f"{field_path}.coverage_code",
                    entity_key,
                    _DISALLOWED_COVERAGE_CODE,
                )
            )
    elif "missing_coverage_code" in reason or "unknown code" in reason:
        findings.append(
            _finding(
                "INVALID_COVERAGE_CODE",
                f"{field_path}.coverage_code",
                entity_key,
                _INVALID_COVERAGE_CODE,
            )
        )
    elif "family mismatch" in reason:
        findings.append(
            _finding(
                "COVERAGE_FAMILY_MISMATCH",
                field_path,
                entity_key,
                _COVERAGE_FAMILY_MISMATCH,
            )
        )
    elif "structure mismatch" in reason:
        findings.append(
            _finding(
                "LIMIT_STRUCTURE_MISMATCH",
                field_path,
                entity_key,
                _LIMIT_STRUCTURE_MISMATCH,
            )
        )
    elif "forbidden limit keys" in reason:
        findings.append(
            _finding(
                "DISALLOWED_LIMIT_KEY",
                field_path,
                entity_key,
                _DISALLOWED_LIMIT_KEY,
            )
        )
    elif "deductible is required" in reason:
        findings.append(
            _finding(
                "INVALID_DEDUCTIBLE",
                field_path,
                entity_key,
                _REQUIRED_DEDUCTIBLE,
            )
        )


def _validate_coverages(result: Mapping[str, Any], findings: list[ValidationFinding]) -> None:
    audit = _as_dict(result.get("extraction_audit"))
    for index, entry in enumerate(_as_list(audit.get("rejected_coverages"))):
        _rejected_coverage_finding(index, entry, findings)

    for index, coverage in enumerate(_as_list(result.get("coverages"))):
        row = coverage if isinstance(coverage, dict) else {}
        base_path = f"coverages[{index}]"
        entity_key = f"coverage[{index}]"
        code = row.get("coverage_code")
        registry = COVERAGE_REGISTRY.get(code) if isinstance(code, str) else None
        if registry is None:
            findings.append(
                _finding(
                    "INVALID_COVERAGE_CODE",
                    f"{base_path}.coverage_code",
                    entity_key,
                    _INVALID_COVERAGE_CODE,
                )
            )
            limits = row.get("limits")
            if isinstance(limits, dict):
                for key in sorted(limits, key=str):
                    if key in _LIMIT_KEYS:
                        _validate_limit_value(
                            limits.get(key),
                            f"{base_path}.limits.{key}",
                            entity_key,
                            findings,
                        )
            elif limits is not None:
                findings.append(
                    _finding(
                        "INVALID_LIMIT",
                        f"{base_path}.limits",
                        entity_key,
                        _INVALID_LIMIT,
                    )
                )
            _validate_limit_value(
                row.get("deductible"),
                f"{base_path}.deductible",
                entity_key,
                findings,
                deductible=True,
            )
            continue

        if not is_coverage_allowed_for_policy_type(code, "personal_auto"):
            findings.append(
                _finding(
                    "DISALLOWED_COVERAGE_CODE",
                    f"{base_path}.coverage_code",
                    entity_key,
                    _DISALLOWED_COVERAGE_CODE,
                )
            )
        if _is_present(row.get("family")) and row.get("family") != registry.get("family"):
            findings.append(
                _finding(
                    "COVERAGE_FAMILY_MISMATCH",
                    f"{base_path}.family",
                    entity_key,
                    _COVERAGE_FAMILY_MISMATCH,
                )
            )
        if _is_present(row.get("limit_structure")) and row.get("limit_structure") != registry.get(
            "limit_structure"
        ):
            findings.append(
                _finding(
                    "LIMIT_STRUCTURE_MISMATCH",
                    f"{base_path}.limit_structure",
                    entity_key,
                    _LIMIT_STRUCTURE_MISMATCH,
                )
            )

        limits = row.get("limits")
        if limits is not None and not isinstance(limits, dict):
            findings.append(
                _finding(
                    "INVALID_LIMIT",
                    f"{base_path}.limits",
                    entity_key,
                    _INVALID_LIMIT,
                )
            )
            limits = {}
        limits = limits or {}
        allowed_limits = set(registry.get("allowed_limits") or ())
        for key in sorted(limits, key=str):
            value = limits.get(key)
            if not _is_present(value):
                continue
            if key not in _LIMIT_KEYS or key not in allowed_limits:
                path = f"{base_path}.limits.{key}" if key in _LIMIT_KEYS else f"{base_path}.limits"
                findings.append(
                    _finding(
                        "DISALLOWED_LIMIT_KEY",
                        path,
                        entity_key,
                        _DISALLOWED_LIMIT_KEY,
                    )
                )
            if key in _LIMIT_KEYS:
                _validate_limit_value(
                    value,
                    f"{base_path}.limits.{key}",
                    entity_key,
                    findings,
                )

        deductible = row.get("deductible")
        if registry.get("limit_structure") == "deductible_only" and not _is_present(deductible):
            findings.append(
                _finding(
                    "INVALID_DEDUCTIBLE",
                    f"{base_path}.deductible",
                    entity_key,
                    _REQUIRED_DEDUCTIBLE,
                )
            )
        _validate_limit_value(
            deductible,
            f"{base_path}.deductible",
            entity_key,
            findings,
            deductible=True,
        )


def _validate_vehicle_references(
    result: Mapping[str, Any], valid_vins: set[str], findings: list[ValidationFinding]
) -> None:
    for index, coverage in enumerate(_as_list(result.get("coverages"))):
        row = coverage if isinstance(coverage, dict) else {}
        raw_vin = row.get("vehicle_vin")
        if not _is_present(raw_vin):
            continue
        reference = normalize_vin(raw_vin) or _legacy_vin_key(raw_vin)
        if reference not in valid_vins:
            findings.append(
                _finding(
                    "BROKEN_VEHICLE_REFERENCE",
                    f"coverages[{index}].vehicle_vin",
                    f"coverage[{index}]",
                    _BROKEN_VEHICLE_REFERENCE,
                )
            )


def _validate_duplicate_vins(result: Mapping[str, Any], findings: list[ValidationFinding]) -> None:
    seen: dict[str, int] = {}
    for index, vehicle in enumerate(_as_list(result.get("vehicles"))):
        row = vehicle if isinstance(vehicle, dict) else {}
        normalized = normalize_vin(row.get("vin")) if _is_present(row.get("vin")) else None
        if normalized is None:
            continue
        if normalized in seen:
            findings.append(
                _finding(
                    "DUPLICATE_VIN",
                    f"vehicles[{index}].vin",
                    f"vehicle[{index}]",
                    _DUPLICATE_VIN,
                    severity="WARNING",
                )
            )
        else:
            seen[normalized] = index


def _identity_component(value: Any, *, vin: bool = False) -> str:
    if not _is_present(value):
        return ""
    if vin:
        normalized = normalize_vin(value)
        if normalized is not None:
            return normalized
    return str(value).strip()


def _validate_duplicate_coverages(
    result: Mapping[str, Any], findings: list[ValidationFinding]
) -> None:
    seen: dict[tuple[str, str], int] = {}
    for index, coverage in enumerate(_as_list(result.get("coverages"))):
        row = coverage if isinstance(coverage, dict) else {}
        code = _identity_component(row.get("coverage_code"))
        if not code:
            continue
        identity = (code, _identity_component(row.get("vehicle_vin"), vin=True))
        if identity in seen:
            findings.append(
                _finding(
                    "DUPLICATE_COVERAGE_IDENTITY",
                    f"coverages[{index}]",
                    f"coverage[{index}]",
                    _DUPLICATE_COVERAGE,
                    severity="WARNING",
                )
            )
        else:
            seen[identity] = index


def _validate_product_disagreement(
    result: Mapping[str, Any], context: Any, findings: list[ValidationFinding]
) -> None:
    audit = _as_dict(result.get("extraction_audit"))
    warnings = audit.get("classification_warnings")
    context_warnings = getattr(context, "classification_warnings", None)
    has_warning = any(_is_present(item) for item in _as_list(warnings)) or any(
        _is_present(item) for item in _as_list(context_warnings)
    )
    selected = audit.get("user_selected_policy_type") or getattr(
        context, "user_selected_policy_type", None
    )
    classification = _classification(result, context)
    model_policy = classification.get("model_policy_type") or classification.get(
        "detected_policy_type"
    )
    context_classification = getattr(context, "classification", None)
    context_policy = (
        context_classification.get("policy_type")
        if isinstance(context_classification, dict)
        else None
    )
    observed_policies = (
        model_policy,
        context_policy,
        classification.get("policy_type"),
    )
    if _is_present(selected) and any(
        _is_present(candidate) and str(selected) != str(candidate)
        for candidate in observed_policies
    ):
        has_warning = True
    if has_warning:
        findings.append(
            _finding(
                "PRODUCT_MISMATCH",
                "classification.policy_type",
                "classification[0]",
                _PRODUCT_MISMATCH,
                severity="WARNING",
            )
        )


def validate_personal_auto(
    final_result: Mapping[str, Any], context: Any = None, processor: Any = None
) -> ValidationResult:
    """Inspect an assembled Personal Auto payload and return deterministic findings.

    ``processor`` is accepted only for profile-hook compatibility and is never
    used. Commercial-auto-only checks (DOT/MC/MCS-90, cargo/trucking fleet
    audits, HNOA endorsement metadata) are intentionally excluded.
    """
    del processor
    result = final_result if isinstance(final_result, Mapping) else {}
    findings: list[ValidationFinding] = []

    _validate_required_core_fields(result, context, findings)
    _validate_date_ranges(result, context, findings)
    valid_vins = _validate_vehicles(result, findings)
    _validate_naic(result, context, findings)
    _validate_coverages(result, findings)
    _validate_vehicle_references(result, valid_vins, findings)
    _validate_duplicate_vins(result, findings)
    _validate_duplicate_coverages(result, findings)
    _validate_product_disagreement(result, context, findings)
    return ValidationResult(tuple(findings))


__all__ = ["validate_personal_auto"]
