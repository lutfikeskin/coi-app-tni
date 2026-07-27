"""Shared validation for conflict-safe manual policy scalar edits."""

from __future__ import annotations

from datetime import date


POLICY_SCALAR_FIELDS = (
    "insured_name",
    "business_name",
    "carrier_name",
    "underwriter_name",
    "naic_number",
    "effective_date",
    "expiration_date",
    "premium",
    "financial_responsibility_name",
    "insured_address",
    "insured_city",
    "insured_state_code",
    "insured_zip",
)


def validate_policy_scalar_update(
    values: dict[str, str | None],
) -> tuple[dict[str, str | None], dict[str, str]]:
    cleaned = {field: str(values.get(field) or "").strip() for field in POLICY_SCALAR_FIELDS}
    errors: dict[str, str] = {}
    if not cleaned["insured_name"]:
        errors["insured_name"] = "Insured name is required."
    length_limits = {
        "insured_name": 255,
        "business_name": 255,
        "carrier_name": 255,
        "underwriter_name": 255,
        "naic_number": 32,
        "premium": 80,
        "financial_responsibility_name": 255,
        "insured_address": 255,
        "insured_city": 120,
        "insured_zip": 20,
    }
    for field, limit in length_limits.items():
        if len(cleaned[field]) > limit:
            errors[field] = f"Must be {limit} characters or fewer."
    state = cleaned["insured_state_code"].upper()
    cleaned["insured_state_code"] = state
    if state and (len(state) != 2 or not state.isalpha()):
        errors["insured_state_code"] = "Use a two-letter state code."
    parsed_dates: dict[str, date | None] = {}
    for field in ("effective_date", "expiration_date"):
        try:
            parsed_dates[field] = date.fromisoformat(cleaned[field]) if cleaned[field] else None
        except ValueError:
            errors[field] = "Use a valid date."
            parsed_dates[field] = None
    if (
        parsed_dates["effective_date"]
        and parsed_dates["expiration_date"]
        and parsed_dates["expiration_date"] < parsed_dates["effective_date"]
    ):
        errors["expiration_date"] = "Expiration must not be before the effective date."
    if any(ord(character) < 32 for character in cleaned["premium"]):
        errors["premium"] = "Premium contains unsupported characters."
    return {key: (value or None) for key, value in cleaned.items()}, errors
