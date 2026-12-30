"""General Liability composed full-policy response schema.

Built from the shared declarations and coverage pieces in
``policyextract.prompting.schemas`` without auto-only schedules or motor
carrier compliance fields. Key order is part of the request contract.
"""

import copy

from policyextract.prompting.schemas import (
    _BASE_COVERAGE_ITEM_PROPS,
    _BASE_DECLARATIONS_FIELDS,
    _BASE_DECLARATIONS_REQUIRED,
    ADDITIONAL_POLICIES_SCHEMA,
    CLASSIFICATION_SCHEMA,
    _nbool,
    _nint,
    _nstr,
)

GENERAL_LIABILITY_DECLARATIONS_SCHEMA = {
    "type": "OBJECT",
    "properties": dict(_BASE_DECLARATIONS_FIELDS),
    "required": list(_BASE_DECLARATIONS_REQUIRED),
}

GENERAL_LIABILITY_COVERAGE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "coverages": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    **_BASE_COVERAGE_ITEM_PROPS,
                    "limit_descriptor": _nstr(
                        "Use for non-numeric limit labels such as Excluded or Included "
                        "instead of fabricating numbers."
                    ),
                },
            },
        }
    },
}

GENERAL_LIABILITY_DETAILS_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "coverage_trigger": {
            "type": "STRING",
            "enum": ["occurrence", "claims_made", "unknown"],
            "nullable": True,
        },
        "retroactive_date": _nstr(
            "Retroactive date when coverage_trigger is claims_made; else null."
        ),
        "aggregate_applies_per": {
            "type": "STRING",
            "enum": ["policy", "project", "location", "other", "unknown"],
            "nullable": True,
        },
        "aggregate_applies_other_text": _nstr("Text when aggregate_applies_per is other."),
        "deductible_or_sir_type": {
            "type": "STRING",
            "enum": ["deductible", "sir", "none", "unknown"],
            "nullable": True,
        },
        "deductible_or_sir_amount": _nint(),
        "deductible_or_sir_basis": {
            "type": "STRING",
            "enum": ["per_occurrence", "per_claim", "unknown"],
            "nullable": True,
        },
        "endorsements": {
            "type": "OBJECT",
            "properties": {
                "additional_insured_ongoing_ops": _nbool(),
                "additional_insured_completed_ops": _nbool(),
                "primary_and_noncontributory": _nbool(),
                "waiver_of_subrogation": _nbool(),
                "per_project_aggregate": _nbool(),
                "per_location_aggregate": _nbool(),
                "form_numbers": {"type": "ARRAY", "items": {"type": "STRING"}},
            },
        },
        "classifications": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "class_code": _nstr(),
                    "description": _nstr(),
                    "premium_basis": _nstr(),
                    "exposure": _nstr(),
                    "location_number": _nstr(),
                },
            },
        },
    },
}

GENERAL_LIABILITY_POLICY_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "classification": CLASSIFICATION_SCHEMA,
        "policy": GENERAL_LIABILITY_DECLARATIONS_SCHEMA,
        "coverages": GENERAL_LIABILITY_COVERAGE_SCHEMA["properties"]["coverages"],
        "general_liability": GENERAL_LIABILITY_DETAILS_SCHEMA,
        "additional_policies": copy.deepcopy(ADDITIONAL_POLICIES_SCHEMA),
    },
    "required": ["classification", "policy", "coverages", "general_liability"],
}
