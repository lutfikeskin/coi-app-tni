"""Provider contracts and adapters.

Only modules under this package may import network clients. ``base`` holds the
provider-neutral request, result and usage value objects every provider speaks.
Adapters live in their own modules (``gemini`` holds ``GeminiProvider``) and need
their optional dependency; this package imports none of them, so it imports without
any provider SDK installed.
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
