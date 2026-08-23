"""Commercial Auto composed full-policy response schema."""

from modules.extraction.schemas import (
    CLASSIFICATION_SCHEMA,
    COMPLIANCE_SCHEMA,
    COVERAGE_SCHEMA,
    DECLARATIONS_SCHEMA,
    DRIVER_SCHEMA,
    VEHICLE_SCHEMA,
)

COMMERCIAL_AUTO_FULL_POLICY_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "classification": CLASSIFICATION_SCHEMA,
        "policy": DECLARATIONS_SCHEMA,
        "compliance": COMPLIANCE_SCHEMA,
        "coverages": COVERAGE_SCHEMA["properties"]["coverages"],
        "vehicles": VEHICLE_SCHEMA["properties"]["vehicles"],
        "drivers": DRIVER_SCHEMA["properties"]["drivers"]
    },
    "required": ["classification", "policy", "compliance", "coverages", "vehicles", "drivers"]
}
