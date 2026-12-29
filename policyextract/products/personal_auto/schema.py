"""Personal Auto composed full-policy response schema.

Built from the shared schema pieces in ``policyextract.prompting.schemas``
without the commercial-only fields (compliance block, motor_carrier_id, hnoa,
fl_pip_tier, covered_auto_symbols, etc.). Key order is part of the request
contract. ``policyextract.prompting.schemas`` re-exports these names lazily, as
the same objects.
"""

import copy

from policyextract.prompting.schemas import (
    _BASE_COVERAGE_ITEM_PROPS,
    _BASE_DECLARATIONS_FIELDS,
    _BASE_DECLARATIONS_REQUIRED,
    _BASE_VEHICLE_ITEM_PROPS,
    ADDITIONAL_POLICIES_SCHEMA,
    CLASSIFICATION_SCHEMA,
    DRIVER_SCHEMA,
)

PERSONAL_AUTO_DECLARATIONS_SCHEMA = {
    "type": "OBJECT",
    "properties": dict(_BASE_DECLARATIONS_FIELDS),
    "required": list(_BASE_DECLARATIONS_REQUIRED),
}

PERSONAL_AUTO_COVERAGE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "coverages": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": dict(_BASE_COVERAGE_ITEM_PROPS),
            },
        }
    },
}

PERSONAL_AUTO_VEHICLE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "vehicles": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": dict(_BASE_VEHICLE_ITEM_PROPS),
            },
        }
    },
}

PERSONAL_AUTO_POLICY_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "classification": CLASSIFICATION_SCHEMA,
        "policy": PERSONAL_AUTO_DECLARATIONS_SCHEMA,
        "coverages": PERSONAL_AUTO_COVERAGE_SCHEMA["properties"]["coverages"],
        "vehicles": PERSONAL_AUTO_VEHICLE_SCHEMA["properties"]["vehicles"],
        "drivers": DRIVER_SCHEMA["properties"]["drivers"],
        "additional_policies": copy.deepcopy(ADDITIONAL_POLICIES_SCHEMA),
    },
    "required": ["classification", "policy", "coverages", "vehicles", "drivers"],
}
