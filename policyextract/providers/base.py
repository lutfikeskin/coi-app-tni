"""Provider-neutral structured-generation contracts for extraction.

The extraction runtime only deals in these small value objects.  Provider
adapters may keep SDK objects behind opaque references, but those objects must
not cross this module's boundary.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Protocol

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
class TokenUsage:
    """Provider-neutral token counts for one structured-generation response."""

    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0
    total_tokens: int = 0
    thoughts_tokens: int = 0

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
    thinking_level: str = "minimal"
    response_mime_type: str = "application/json"
    request_type: str = "extraction"
    correlation_id: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "response_schema", _frozen_mapping(self.response_schema))
        object.__setattr__(self, "metadata", _frozen_mapping(self.metadata))

    @property
    def document_ref(self) -> OpaqueDocumentReference | None:
        return self.document


@dataclass(frozen=True, slots=True)
class StructuredGenerationResult:
    """Provider-neutral response and telemetry returned to extraction callers."""

    text: str
    usage: TokenUsage | None = None
    provider_request_id: str | None = None
    model: str | None = None
    latency_ms: int | None = None
    finish_reason: str | None = None
    block_reason: str | None = None
    model_version: str | None = None

    @property
    def usage_metadata(self) -> TokenUsage | None:
        """Compatibility name for callers migrating from SDK response metadata."""
        return self.usage


# Provider-neutral finish/refusal classification shared by routing and runner.
# Kept outside ``__all__`` so ``policyextract.providers`` keeps its exact public surface.
OUTPUT_TRUNCATED_CODE = "OUTPUT_TRUNCATED"
PROVIDER_REFUSED_CODE = "PROVIDER_REFUSED"
PROVIDER_FINISH_REASON_UNEXPECTED_CODE = "PROVIDER_FINISH_REASON_UNEXPECTED"
VERIFICATION_INCOMPLETE_CODE = "VERIFICATION_INCOMPLETE"

REFUSAL_FINISH_REASONS = frozenset(
    {
        "SAFETY",
        "RECITATION",
        "BLOCKLIST",
        "PROHIBITED_CONTENT",
        "SPII",
        "MODEL_ARMOR",
        "IMAGE_SAFETY",
        "IMAGE_PROHIBITED_CONTENT",
        "IMAGE_RECITATION",
    }
)


def _normalized_reason(value: Any) -> str | None:
    if value is None:
        return None
    name = getattr(value, "name", None)
    if isinstance(name, str) and name.strip():
        return name.strip().upper()
    if isinstance(value, str) and value.strip():
        return value.strip().upper()
    return None


def classify_generation_outcome(result: Any) -> tuple[str | None, str | None]:
    """Classify a provider response's finish/block metadata.

    Returns ``(reason_code, raw_detail)`` where ``reason_code`` is None for a
    normal completion (``STOP`` or omitted finish reason with no block reason),
    ``OUTPUT_TRUNCATED`` for ``MAX_TOKENS``, ``PROVIDER_REFUSED`` for safety or
    policy refusals / prompt blocks, and ``PROVIDER_FINISH_REASON_UNEXPECTED``
    for any other non-``STOP`` finish reason.
    """
    block_reason = _normalized_reason(getattr(result, "block_reason", None))
    if block_reason == "BLOCKED_REASON_UNSPECIFIED":
        block_reason = None
    if block_reason is not None:
        return PROVIDER_REFUSED_CODE, block_reason

    finish_reason = _normalized_reason(getattr(result, "finish_reason", None))
    if finish_reason is None or finish_reason == "STOP":
        return None, None
    if finish_reason == "MAX_TOKENS":
        return OUTPUT_TRUNCATED_CODE, finish_reason
    if finish_reason in REFUSAL_FINISH_REASONS:
        return PROVIDER_REFUSED_CODE, finish_reason
    return PROVIDER_FINISH_REASON_UNEXPECTED_CODE, finish_reason


@dataclass(frozen=True, slots=True)
class ChoiceQuestion:
    """One closed question: pick an option id; ``options`` maps each id to when it applies."""

    instructions: str
    options: Mapping[str, str]

    def __post_init__(self) -> None:
        object.__setattr__(self, "options", _frozen_mapping(self.options))


@dataclass(frozen=True, slots=True)
class DecisionRequest:
    """Closed questions about one document, answered without generated text.

    ``last_page`` limits what is read to pages 1 to ``last_page``.
    """

    model: str
    questions: Mapping[str, ChoiceQuestion]
    document: OpaqueDocumentReference
    last_page: int | None = None
    request_type: str = "classification"
    correlation_id: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "questions", MappingProxyType(dict(self.questions)))


@dataclass(frozen=True, slots=True)
class ChoiceAnswer:
    """The chosen option id and its calibrated probability, from 0 to 1."""

    choice: str
    confidence: float


@dataclass(frozen=True, slots=True)
class DecisionResult:
    """One answer per question, under the request's question keys."""

    answers: Mapping[str, ChoiceAnswer]
    usage: TokenUsage | None = None
    model: str | None = None
    latency_ms: int | None = None


class DecisionProvider(Protocol):
    """An optional capability: callers check for ``decide`` and work without it."""

    def decide(self, request: DecisionRequest) -> DecisionResult: ...


class StructuredGenerationProvider(Protocol):
    """The sole operation needed by extraction orchestration and routing."""

    def generate_structured(
        self, request: StructuredGenerationRequest
    ) -> StructuredGenerationResult: ...


class ExtractionProvider(StructuredGenerationProvider, Protocol):
    """Complete provider boundary required by the extraction runtime."""

    def upload_document(self, file_bytes: bytes) -> OpaqueDocumentReference: ...

    def delete_document(self, document: OpaqueDocumentReference) -> None: ...

    def retries_for(self, correlation_id: str) -> int: ...

    def last_call_retries(self) -> int: ...


# Short names are intentionally aliases, not separate contracts.  They keep
# the boundary readable for adapters/tests while retaining the explicit names
# above for production call sites.
DocumentReference = OpaqueDocumentReference
DocumentRef = OpaqueDocumentReference
StructuredGenerationUsage = TokenUsage
UsageMetadata = TokenUsage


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
