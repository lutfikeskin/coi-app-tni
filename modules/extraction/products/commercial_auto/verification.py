"""Compatibility re-export; the implementation lives in `policyextract.products.commercial_auto.verification`.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.products.commercial_auto.verification import (
    MAX_VERIFICATION_TARGETS,
    TARGETED_VERIFICATION_REQUEST_TYPE,
    TARGETED_VERIFICATION_RESPONSE_SCHEMA,
    VERIFICATION_RESOLUTIONS,
    VerificationApplication,
    VerificationTarget,
    build_targeted_verification_request,
    build_verification_metadata,
    build_verification_request,
    eligible_verification_targets,
    mark_cached_verification_metadata,
    parse_and_apply_targeted_verification,
    parse_verification_response,
    select_verification_targets,
)

__all__ = [
    "MAX_VERIFICATION_TARGETS",
    "TARGETED_VERIFICATION_REQUEST_TYPE",
    "TARGETED_VERIFICATION_RESPONSE_SCHEMA",
    "VERIFICATION_RESOLUTIONS",
    "VerificationApplication",
    "VerificationTarget",
    "build_targeted_verification_request",
    "build_verification_metadata",
    "build_verification_request",
    "eligible_verification_targets",
    "mark_cached_verification_metadata",
    "parse_and_apply_targeted_verification",
    "parse_verification_response",
    "select_verification_targets",
]
