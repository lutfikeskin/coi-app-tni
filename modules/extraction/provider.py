"""Provider-neutral structured-generation contracts for extraction.

The extraction runtime only deals in these small value objects.  Provider
adapters may keep SDK objects behind opaque references, but those objects must
not cross this module's boundary.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Mapping, Protocol


JsonMapping = Mapping[str, Any]


def _freeze(value: Any) -> Any:
    """Detach nested request metadata/schema values from caller mutation."""
    if isinstance(value, Mapping):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    if isinstance(value, tuple):
        return tuple(_freeze(item) for item in value)
    if isinstance(value, set):
        return frozenset(_freeze(item) for item in value)
    return value


def _frozen_mapping(value: Mapping[str, Any] | None) -> Mapping[str, Any]:
    frozen = _freeze(value or {})
    return frozen if isinstance(frozen, Mapping) else MappingProxyType({})


@dataclass(frozen=True, slots=True)
class OpaqueDocumentReference:
    """A provider-owned document handle with no SDK object or provider name."""

    token: str

    @property
    def id(self) -> str:
        """Stable-in-process opaque identifier, useful for adapter bookkeeping."""
        return self.token

    @property
    def reference_id(self) -> str:
        return self.token


@dataclass(frozen=True, slots=True)
class OpaqueCacheReference:
    """A provider-owned context-cache handle with no SDK object or provider name."""

    token: str

    @property
    def id(self) -> str:
        return self.token

    @property
    def reference_id(self) -> str:
        return self.token


@dataclass(frozen=True, slots=True)
class TokenUsage:
    """Provider-neutral token counts for one structured-generation response."""

    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0
    total_tokens: int = 0

    # These aliases make the translation from provider SDK usage terminology
    # explicit without requiring SDK terminology in callers.
    @property
    def prompt_tokens(self) -> int:
        return self.input_tokens

    @property
    def cached_content_tokens(self) -> int:
        return self.cached_input_tokens

    @property
    def candidates_tokens(self) -> int:
        return self.output_tokens


@dataclass(frozen=True, slots=True)
class StructuredGenerationRequest:
    """Minimal request understood by an extraction structured-output provider."""

    model: str
    prompt: str
    response_schema: JsonMapping
    document: OpaqueDocumentReference | None = None
    cache: OpaqueCacheReference | None = None
    thinking_level: str = "minimal"
    response_mime_type: str = "application/json"
    request_type: str = "extraction"
    correlation_id: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)
    identifier_values: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "response_schema", _frozen_mapping(self.response_schema))
        object.__setattr__(self, "metadata", _frozen_mapping(self.metadata))
        object.__setattr__(
            self,
            "identifier_values",
            tuple(tuple(pair) for pair in self.identifier_values),
        )

    @property
    def document_ref(self) -> OpaqueDocumentReference | None:
        return self.document

    @property
    def cache_ref(self) -> OpaqueCacheReference | None:
        return self.cache


@dataclass(frozen=True, slots=True)
class StructuredGenerationResult:
    """Provider-neutral response and telemetry returned to extraction callers."""

    text: str
    usage: TokenUsage | None = None
    provider_request_id: str | None = None
    model: str | None = None
    latency_ms: int | None = None

    @property
    def usage_metadata(self) -> TokenUsage | None:
        """Compatibility name for callers migrating from SDK response metadata."""
        return self.usage


class StructuredGenerationProvider(Protocol):
    """The sole operation needed by extraction orchestration and routing."""

    def generate_structured(
        self, request: StructuredGenerationRequest
    ) -> StructuredGenerationResult: ...


class ExtractionProvider(StructuredGenerationProvider, Protocol):
    """Complete provider boundary required by the extraction runtime."""

    def upload_document(self, file_bytes: bytes) -> OpaqueDocumentReference: ...

    def delete_document(self, document: OpaqueDocumentReference) -> None: ...

    def get_reusable_cache(
        self, file_hash: str, cache_store: Any
    ) -> OpaqueCacheReference | None: ...

    def create_cache(
        self, document: OpaqueDocumentReference, ttl: str = "300s"
    ) -> OpaqueCacheReference | None: ...

    def save_cache_metadata(
        self,
        file_hash: str,
        cache_store: Any,
        cache: OpaqueCacheReference,
    ) -> None: ...

    def retries_for(self, correlation_id: str) -> int: ...

    def last_call_retries(self) -> int: ...


# Short names are intentionally aliases, not separate contracts.  They keep
# the boundary readable for adapters/tests while retaining the explicit names
# above for production call sites.
DocumentReference = OpaqueDocumentReference
CacheReference = OpaqueCacheReference
DocumentRef = OpaqueDocumentReference
CacheRef = OpaqueCacheReference
StructuredGenerationUsage = TokenUsage
UsageMetadata = TokenUsage


__all__ = [
    "CacheRef",
    "CacheReference",
    "DocumentRef",
    "DocumentReference",
    "ExtractionProvider",
    "OpaqueCacheReference",
    "OpaqueDocumentReference",
    "StructuredGenerationProvider",
    "StructuredGenerationRequest",
    "StructuredGenerationResult",
    "StructuredGenerationUsage",
    "TokenUsage",
    "UsageMetadata",
]
