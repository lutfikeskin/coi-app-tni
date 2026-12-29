"""Provider-free deterministic validators for assembled Commercial Auto data.

The checks are the shared rules (``policyextract.validation.rules``); this module
says how Commercial Auto applies them.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from policyextract.validation import ValidationResult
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
    "This coverage is not supported for Commercial Auto. "
    "Check the coverage selection against the document."
)

_COMMERCIAL_AUTO_RULES = ProductRules(
    policy_type="commercial_auto",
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
    date_formats=(*DATE_FORMATS, "%m/%d/%y"),
    check_date_formats=True,
    date_format_code="INVALID_DATE_FORMAT",
    date_format_severity="WARNING",
    # A hired or non-owned auto coverage is one per basis and attachment.
    coverage_identity_fields=("hnoa_basis", "hnoa_attached_to"),
)


def validate_commercial_auto(
    final_result: Mapping[str, Any], context: Any = None, processor: Any = None
) -> ValidationResult:
    """Inspect an assembled payload and return findings without changing it.

    ``processor`` is accepted only for profile-hook compatibility and is never
    used.  No provider, persistence, document-text, or repair operation is
    reachable from this function.
    """
    return validate_with_rules(final_result, context, _COMMERCIAL_AUTO_RULES)


__all__ = ["validate_commercial_auto"]
