"""Provider-free deterministic validators for assembled Personal Auto data.

The checks are the shared rules (``policyextract.validation.rules``); this module
says how Personal Auto applies them. Its differences from Commercial Auto came with
PR #164 and are kept as they are: more required fields (a missing expiration date,
named insured or carrier is a WARNING), findings for dates that do not parse, the
two-digit-year date format, the pre-1981 VIN rule, the family and limit-structure
checks only when the row has them, and a coverage identity of code and vehicle.
Commercial-auto-only checks (DOT/MC/MCS-90, cargo/trucking fleet audits, HNOA
endorsement metadata) are intentionally excluded.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from policyextract.validation.result import ValidationResult
from policyextract.validation.rules import (
    DATE_FORMATS,
    MISSING_CARRIER_NAME,
    MISSING_EFFECTIVE_DATE,
    MISSING_EXPIRATION_DATE,
    MISSING_INSURED_NAME,
    MISSING_POLICY_NUMBER,
    ProductRules,
    RequiredField,
    coi_fallback_insured_name,
    validate_with_rules,
)

# Static: the message names the product, never a policy value.
_DISALLOWED_COVERAGE_CODE = (
    "This coverage is not supported for Personal Auto. "
    "Check the coverage selection against the document."
)

_PERSONAL_AUTO_RULES = ProductRules(
    policy_type="personal_auto",
    disallowed_coverage_message=_DISALLOWED_COVERAGE_CODE,
    policy_required_fields=(
        RequiredField("policy_number", "MISSING_POLICY_NUMBER", MISSING_POLICY_NUMBER),
        RequiredField("effective_date", "MISSING_EFFECTIVE_DATE", MISSING_EFFECTIVE_DATE),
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
        RequiredField("effective_date", "MISSING_EFFECTIVE_DATE", MISSING_EFFECTIVE_DATE),
    ),
    date_formats=(*DATE_FORMATS, "%m/%d/%y"),
    policy_document_type_fallback=True,
    check_date_formats=True,
    pre_standard_vins=True,
    coverage_shape_checks_when_present=True,
)


def validate_personal_auto(
    final_result: Mapping[str, Any], context: Any = None, processor: Any = None
) -> ValidationResult:
    """Inspect an assembled Personal Auto payload and return deterministic findings.

    ``processor`` is accepted only for profile-hook compatibility and is never
    used.
    """
    del processor
    return validate_with_rules(final_result, context, _PERSONAL_AUTO_RULES)


__all__ = ["validate_personal_auto"]
