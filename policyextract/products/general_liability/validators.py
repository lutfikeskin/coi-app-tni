"""Provider-free deterministic validators for assembled General Liability data.

Composes the shared rules (``policyextract.validation.rules``) with
General-Liability-specific deterministic checks for required GL limit pairs,
claims-made retroactive dates, sub-limit ordering, unexpected vehicle
schedules, and ambiguous coverage triggers.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from policyextract.validation.result import (
    ValidationFinding,
    ValidationResult,
    register_validation_code,
)
from policyextract.validation.rules import (
    DATE_FORMATS,
    MISSING_CARRIER_NAME,
    MISSING_EFFECTIVE_DATE,
    MISSING_EXPIRATION_DATE,
    MISSING_INSURED_NAME,
    MISSING_POLICY_NUMBER,
    ProductRules,
    RequiredField,
    as_dict,
    as_list,
    coi_fallback_insured_name,
    document_type,
    finding,
    is_coi,
    is_present,
    parse_supported_date,
    validate_with_rules,
)

MISSING_GL_OCCURRENCE = register_validation_code("MISSING_GL_OCCURRENCE")
MISSING_GL_AGGREGATE = register_validation_code("MISSING_GL_AGGREGATE")
CLAIMS_MADE_MISSING_RETRO_DATE = register_validation_code("CLAIMS_MADE_MISSING_RETRO_DATE")
INVALID_GL_SUBLIMIT_ORDER = register_validation_code("INVALID_GL_SUBLIMIT_ORDER")
UNEXPECTED_VEHICLE_SCHEDULE = register_validation_code("UNEXPECTED_VEHICLE_SCHEDULE")
AMBIGUOUS_GL_TRIGGER = register_validation_code("AMBIGUOUS_GL_TRIGGER")

_DISALLOWED_COVERAGE_CODE = (
    "This coverage is not supported for General Liability. "
    "Check the coverage selection against the document."
)

_MISSING_GL_OCCURRENCE_MESSAGE = (
    "General Liability declarations include GL coverages without an Each Occurrence limit; "
    "verify against the document."
)
_MISSING_GL_AGGREGATE_MESSAGE = (
    "General Liability declarations include an Each Occurrence limit without a General Aggregate "
    "limit; verify against the document."
)
_CLAIMS_MADE_MISSING_RETRO_DATE_MESSAGE = (
    "Claims-made General Liability policy is missing a valid retroactive date; "
    "verify against the document."
)
_INVALID_GL_SUBLIMIT_ORDER_MESSAGE = (
    "General Liability sub-limits are inconsistent with the Each Occurrence limit; "
    "verify against the document."
)
_UNEXPECTED_VEHICLE_SCHEDULE_MESSAGE = (
    "Standalone General Liability extraction contains a vehicle schedule; "
    "verify whether this document is a package or commercial auto policy."
)
_AMBIGUOUS_GL_TRIGGER_MESSAGE = (
    "General Liability coverage trigger (occurrence vs claims-made) is missing or unknown; "
    "verify against the document."
)

_GL_DATE_FORMATS = (*DATE_FORMATS, "%m/%d/%y")
_DECLARATIONS_DOCUMENT_TYPES = frozenset({"declarations_page", "renewal_declarations"})
_KNOWN_GL_TRIGGERS = frozenset({"occurrence", "claims_made"})
_GL_RELATED_CODES = frozenset(
    {
        "GL_AGGREGATE",
        "GL_PRODUCTS_COMP_OPS",
        "GL_PERSONAL_ADV_INJURY",
        "GL_DAMAGE_RENTED_PREMISES",
        "MED_PAY",
    }
)

_GENERAL_LIABILITY_RULES = ProductRules(
    policy_type="general_liability",
    disallowed_coverage_message=_DISALLOWED_COVERAGE_CODE,
    policy_required_fields=(
        RequiredField("policy_number", "MISSING_POLICY_NUMBER", MISSING_POLICY_NUMBER),
        RequiredField(
            "effective_date",
            "MISSING_EFFECTIVE_DATE",
            MISSING_EFFECTIVE_DATE,
            severity="WARNING",
        ),
        RequiredField(
            "expiration_date",
            "MISSING_EXPIRATION_DATE",
            MISSING_EXPIRATION_DATE,
            severity="WARNING",
        ),
        RequiredField(
            "insured_name",
            "MISSING_INSURED_NAME",
            MISSING_INSURED_NAME,
            severity="WARNING",
            coi_fallback=coi_fallback_insured_name,
        ),
        RequiredField(
            "carrier_name",
            "MISSING_CARRIER_NAME",
            MISSING_CARRIER_NAME,
            severity="WARNING",
        ),
    ),
    endorsement_required_fields=(
        RequiredField("parent_policy_number", "MISSING_POLICY_NUMBER", MISSING_POLICY_NUMBER),
        RequiredField(
            "effective_date",
            "MISSING_EFFECTIVE_DATE",
            MISSING_EFFECTIVE_DATE,
            severity="WARNING",
        ),
    ),
    date_formats=_GL_DATE_FORMATS,
    check_date_formats=True,
    date_format_code="INVALID_DATE_FORMAT",
    date_format_severity="WARNING",
)


def _is_full_policy_declarations(result: Mapping[str, Any], context: Any) -> bool:
    doc = document_type(result, context, _GENERAL_LIABILITY_RULES)
    if doc not in _DECLARATIONS_DOCUMENT_TYPES:
        return False
    if is_coi(result, doc):
        return False
    return doc != "endorsement" and result.get("policy_data_source") != "endorsement_summary"


def _gl_details(result: Mapping[str, Any]) -> dict[str, Any]:
    details: dict[str, Any] = {}
    product_data = result.get("product_data")
    if isinstance(product_data, Mapping) and isinstance(
        product_data.get("general_liability"), Mapping
    ):
        details.update(product_data["general_liability"])
    elif isinstance(result.get("general_liability"), Mapping):
        details.update(result["general_liability"])
    extensions = result.get("product_extensions")
    if isinstance(extensions, Mapping):
        prefix = "general_liability."
        for key, value in extensions.items():
            if isinstance(key, str) and key.startswith(prefix):
                field = key[len(prefix) :]
                if field and "." not in field:
                    details[field] = value
    return details


def _positive_or_zero_int(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


def _validate_gl_limits(
    result: Mapping[str, Any],
    *,
    is_declarations: bool,
    findings: list[ValidationFinding],
) -> None:
    coverages = [row for row in as_list(result.get("coverages")) if isinstance(row, Mapping)]
    codes = {str(row.get("coverage_code") or "") for row in coverages}

    if is_declarations:
        has_occurrence = "GL_OCCURRENCE" in codes
        has_aggregate = "GL_AGGREGATE" in codes
        has_other_gl = bool(codes & _GL_RELATED_CODES)
        if has_other_gl and not has_occurrence:
            findings.append(
                finding(
                    MISSING_GL_OCCURRENCE,
                    "coverages",
                    "policy[0]",
                    _MISSING_GL_OCCURRENCE_MESSAGE,
                    severity="WARNING",
                )
            )
        if has_occurrence and not has_aggregate:
            findings.append(
                finding(
                    MISSING_GL_AGGREGATE,
                    "coverages",
                    "policy[0]",
                    _MISSING_GL_AGGREGATE_MESSAGE,
                    severity="WARNING",
                )
            )

    occurrence_values: list[int] = []
    for row in coverages:
        if row.get("coverage_code") == "GL_OCCURRENCE":
            limits = as_dict(row.get("limits"))
            val = _positive_or_zero_int(limits.get("per_occurrence"))
            if val is not None:
                occurrence_values.append(val)
    if not occurrence_values:
        return

    max_occurrence = max(occurrence_values)
    for index, row in enumerate(as_list(result.get("coverages"))):
        if not isinstance(row, Mapping):
            continue
        code = row.get("coverage_code")
        limits = as_dict(row.get("limits"))
        if code == "GL_PRODUCTS_COMP_OPS":
            val = _positive_or_zero_int(limits.get("aggregate"))
            if val is not None and val < max_occurrence:
                findings.append(
                    finding(
                        INVALID_GL_SUBLIMIT_ORDER,
                        f"coverages[{index}].limits.aggregate",
                        f"coverage[{index}]",
                        _INVALID_GL_SUBLIMIT_ORDER_MESSAGE,
                        severity="WARNING",
                    )
                )
        elif code in {"GL_DAMAGE_RENTED_PREMISES", "GL_PERSONAL_ADV_INJURY"}:
            val = _positive_or_zero_int(limits.get("per_occurrence"))
            if val is not None and val > max_occurrence:
                findings.append(
                    finding(
                        INVALID_GL_SUBLIMIT_ORDER,
                        f"coverages[{index}].limits.per_occurrence",
                        f"coverage[{index}]",
                        _INVALID_GL_SUBLIMIT_ORDER_MESSAGE,
                        severity="WARNING",
                    )
                )
        elif code == "MED_PAY":
            val = _positive_or_zero_int(limits.get("per_person"))
            if val is not None and val > max_occurrence:
                findings.append(
                    finding(
                        INVALID_GL_SUBLIMIT_ORDER,
                        f"coverages[{index}].limits.per_person",
                        f"coverage[{index}]",
                        _INVALID_GL_SUBLIMIT_ORDER_MESSAGE,
                        severity="WARNING",
                    )
                )


def _validate_gl_details(
    result: Mapping[str, Any],
    *,
    is_declarations: bool,
    findings: list[ValidationFinding],
) -> None:
    details = _gl_details(result)
    raw_trigger = details.get("coverage_trigger")
    trigger = str(raw_trigger).strip().lower() if is_present(raw_trigger) else ""

    if is_declarations and trigger not in _KNOWN_GL_TRIGGERS:
        findings.append(
            finding(
                AMBIGUOUS_GL_TRIGGER,
                "product_data.general_liability.coverage_trigger",
                "policy[0]",
                _AMBIGUOUS_GL_TRIGGER_MESSAGE,
                severity="WARNING",
            )
        )

    if trigger == "claims_made":
        retro = details.get("retroactive_date")
        if not is_present(retro) or parse_supported_date(retro, _GL_DATE_FORMATS) is None:
            findings.append(
                finding(
                    CLAIMS_MADE_MISSING_RETRO_DATE,
                    "product_data.general_liability.retroactive_date",
                    "policy[0]",
                    _CLAIMS_MADE_MISSING_RETRO_DATE_MESSAGE,
                    severity="WARNING",
                )
            )


def _validate_no_unexpected_vehicles(
    result: Mapping[str, Any], findings: list[ValidationFinding]
) -> None:
    if as_list(result.get("vehicles")):
        findings.append(
            finding(
                UNEXPECTED_VEHICLE_SCHEDULE,
                "vehicles",
                "policy[0]",
                _UNEXPECTED_VEHICLE_SCHEDULE_MESSAGE,
                severity="WARNING",
            )
        )


def validate_general_liability(
    final_result: Mapping[str, Any], context: Any = None, processor: Any = None
) -> ValidationResult:
    """Inspect an assembled General Liability payload and return deterministic findings."""
    del processor
    result = final_result if isinstance(final_result, Mapping) else {}
    base = validate_with_rules(result, context, _GENERAL_LIABILITY_RULES)
    extra_findings: list[ValidationFinding] = []
    is_declarations = _is_full_policy_declarations(result, context)

    _validate_gl_limits(result, is_declarations=is_declarations, findings=extra_findings)
    _validate_gl_details(result, is_declarations=is_declarations, findings=extra_findings)
    _validate_no_unexpected_vehicles(result, extra_findings)

    return ValidationResult((*base.findings, *extra_findings))


__all__ = [
    "AMBIGUOUS_GL_TRIGGER",
    "CLAIMS_MADE_MISSING_RETRO_DATE",
    "INVALID_GL_SUBLIMIT_ORDER",
    "MISSING_GL_AGGREGATE",
    "MISSING_GL_OCCURRENCE",
    "UNEXPECTED_VEHICLE_SCHEDULE",
    "validate_general_liability",
]
