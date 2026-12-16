"""Compatibility re-export; the implementation lives in `policyextract.providers.base`.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.providers.base import (
    ChoiceAnswer,
    ChoiceQuestion,
    DecisionProvider,
    DecisionRequest,
    DecisionResult,
    DocumentRef,
    DocumentReference,
    ExtractionProvider,
    OpaqueDocumentReference,
    StructuredGenerationProvider,
    StructuredGenerationRequest,
    StructuredGenerationResult,
    StructuredGenerationUsage,
    TokenUsage,
    UsageMetadata,
)

__all__ = [
    "ChoiceAnswer",
    "ChoiceQuestion",
    "DecisionProvider",
    "DecisionRequest",
    "DecisionResult",
    "DocumentRef",
    "DocumentReference",
    "ExtractionProvider",
    "OpaqueDocumentReference",
    "StructuredGenerationProvider",
    "StructuredGenerationRequest",
    "StructuredGenerationResult",
    "StructuredGenerationUsage",
    "TokenUsage",
    "UsageMetadata",
]
