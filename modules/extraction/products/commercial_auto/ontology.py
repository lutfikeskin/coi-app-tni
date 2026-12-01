"""Commercial Auto coverage-family constraint.

This module is the authority for which coverage families Commercial Auto
may emit. ``POLICY_TYPE_CONSTRAINTS['commercial_auto']`` is a compatibility
alias to ``COMMERCIAL_AUTO_CONSTRAINT``, not a copy.
"""

COMMERCIAL_AUTO_ALLOWED_FAMILIES = [
    "auto_liability",
    "non_trucking_liability",
    "uninsured_motorist",
    "underinsured_motorist",
    "physical_damage",
    "medical_payments",
    "pip",
    "cargo",
    "general_liability",
    "other",
]

COMMERCIAL_AUTO_CONSTRAINT = {
    "allowed_families": COMMERCIAL_AUTO_ALLOWED_FAMILIES,
}
