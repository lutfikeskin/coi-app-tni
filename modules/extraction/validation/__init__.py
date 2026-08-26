"""Provider-free deterministic validation runtime for extraction results."""

from .result import (
    MAX_SUMMARY_IDENTIFIERS,
    SEVERITIES,
    ValidationFinding,
    ValidationResult,
    build_validation_metadata,
    serialize_findings,
    summarize_findings,
)

__all__ = [
    "MAX_SUMMARY_IDENTIFIERS",
    "SEVERITIES",
    "ValidationFinding",
    "ValidationResult",
    "build_validation_metadata",
    "serialize_findings",
    "summarize_findings",
]
