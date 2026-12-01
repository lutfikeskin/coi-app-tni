"""NAIC helpers for policy persistence and review.

NAIC normalization and the carrier-name registry live in policyextract._util.naic
and are re-exported here for compatibility. Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract._util.naic import (
    NAIC_MAPPINGS,
    NULLISH_NAIC_VALUES,
    _lookup_naic_for_name,
    normalize_naic,
    resolve_naic_number,
)

__all__ = [
    "NAIC_MAPPINGS",
    "NULLISH_NAIC_VALUES",
    "get_naic_for_carrier",
    "normalize_naic",
    "normalize_policy_naic_fields",
    "resolve_naic_number",
    "resolve_review_naic",
]


def _existing_policy_value(existing_policy, field_name):
    if existing_policy is None:
        return None
    if isinstance(existing_policy, dict):
        return existing_policy.get(field_name)
    return getattr(existing_policy, field_name, None)


def normalize_policy_naic_fields(policy_data: dict, existing_policy=None) -> None:
    """Normalize/resolve policy NAIC in-place before persistence or history diff."""
    insurer_keys = {"naic_number", "carrier_name", "underwriter_name"}
    if existing_policy is not None and not insurer_keys.intersection(policy_data):
        return

    explicit_naic = policy_data.get("naic_number")
    policy_data["naic_number"] = resolve_naic_number(
        explicit_naic=explicit_naic,
        carrier_name=policy_data.get(
            "carrier_name",
            _existing_policy_value(existing_policy, "carrier_name"),
        ),
        underwriter_name=policy_data.get(
            "underwriter_name",
            _existing_policy_value(existing_policy, "underwriter_name"),
        ),
    )


def resolve_review_naic(policy: dict) -> tuple[str, str | None]:
    """Return the review-field NAIC value and a warning when manual attention is needed."""
    raw_naic = policy.get("naic_number")
    resolved = resolve_naic_number(
        explicit_naic=raw_naic,
        carrier_name=policy.get("carrier_name"),
        underwriter_name=policy.get("underwriter_name"),
    )
    if resolved:
        if raw_naic and not normalize_naic(raw_naic):
            return resolved, "Invalid extracted NAIC was replaced from the carrier registry."
        return resolved, None
    if raw_naic and not normalize_naic(raw_naic):
        return "", "Invalid NAIC format. Enter a 5-digit NAIC code before issuing a COI."
    return "", "Missing NAIC. Enter a 5-digit NAIC code before issuing a COI."


def get_naic_for_carrier(carrier_name):
    """
    Compatibility wrapper for older call sites.
    Prefer resolve_naic_number(...) for new code.
    """
    return _lookup_naic_for_name(carrier_name) or ""
