"""Commercial Auto composed full-policy response schema."""

import copy

from policyextract.prompting.schemas import (
    ADDITIONAL_POLICIES_SCHEMA,
    CLASSIFICATION_SCHEMA,
    COMPLIANCE_SCHEMA,
    COVERAGE_SCHEMA,
    DECLARATIONS_SCHEMA,
    DRIVER_SCHEMA,
    VEHICLE_SCHEMA,
)

# Each Commercial Auto coverage row must state its deductible (null when none is
# printed), so a printed schedule deductible is not silently left out.
_COVERAGES = copy.deepcopy(COVERAGE_SCHEMA["properties"]["coverages"])
_COVERAGES["items"]["properties"]["deductible"] = {
    "type": "INTEGER",
    "nullable": True,
    "description": "Deductible printed for this row, including a vehicle schedule column; 0 when $0 is printed; null only when none is printed.",
}
_COVERAGES["items"]["required"] = ["coverage_code", "deductible"]

COMMERCIAL_AUTO_FULL_POLICY_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "classification": CLASSIFICATION_SCHEMA,
        "policy": DECLARATIONS_SCHEMA,
        "compliance": COMPLIANCE_SCHEMA,
        "coverages": _COVERAGES,
        "vehicles": VEHICLE_SCHEMA["properties"]["vehicles"],
        "drivers": DRIVER_SCHEMA["properties"]["drivers"],
        "additional_policies": copy.deepcopy(ADDITIONAL_POLICIES_SCHEMA),
    },
    "required": ["classification", "policy", "compliance", "coverages", "vehicles", "drivers"],
}
