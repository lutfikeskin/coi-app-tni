"""Provider contracts and, from Milestone 3c of the extraction library ExecPlan, adapters.

Only modules under this package may import network clients. ``base`` holds the
provider-neutral request, result and usage value objects every provider speaks.
"""

from policyextract.providers.base import (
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
