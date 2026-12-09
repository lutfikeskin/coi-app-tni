"""Compatibility re-export; the implementation lives in `policyextract.prompting.schemas`.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

import policyextract.prompting.schemas as _library
from policyextract.prompting.schemas import (
    CLASSIFICATION_SCHEMA,
    COI_SUMMARY_SCHEMA,
    COMPLIANCE_SCHEMA,
    COVERAGE_SCHEMA,
    DECLARATIONS_SCHEMA,
    DRIVER_SCHEMA,
    ENDORSEMENT_SCHEMA,
    PERSONAL_AUTO_COVERAGE_SCHEMA,
    PERSONAL_AUTO_DECLARATIONS_SCHEMA,
    PERSONAL_AUTO_POLICY_SCHEMA,
    PERSONAL_AUTO_VEHICLE_SCHEMA,
    VEHICLE_SCHEMA,
    build_complete_policy_schema,
)

__all__ = [
    "CLASSIFICATION_SCHEMA",
    "COI_SUMMARY_SCHEMA",
    "COMPLIANCE_SCHEMA",
    "COVERAGE_SCHEMA",
    "DECLARATIONS_SCHEMA",
    "DRIVER_SCHEMA",
    "ENDORSEMENT_SCHEMA",
    "PERSONAL_AUTO_COVERAGE_SCHEMA",
    "PERSONAL_AUTO_DECLARATIONS_SCHEMA",
    "PERSONAL_AUTO_POLICY_SCHEMA",
    "PERSONAL_AUTO_VEHICLE_SCHEMA",
    "VEHICLE_SCHEMA",
    "build_complete_policy_schema",
]


def __getattr__(name: str):
    # COMPLETE_POLICY_SCHEMA stays lazy, as in the library module: it is the Commercial
    # Auto schema, and reading it eagerly would import the product module with this one.
    if name == "COMPLETE_POLICY_SCHEMA":
        return _library.COMPLETE_POLICY_SCHEMA
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | {"COMPLETE_POLICY_SCHEMA"})
