"""Provider-neutral, in-memory contracts for the extraction migration.

These types deliberately describe work without selecting a provider or changing
the existing Gemini runtime.  They are not persistence models.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping, Protocol


CONTRACT_VERSION = "v1"


def _frozen_mapping(values: Mapping[str, Any] | None = None) -> Mapping[str, Any]:
    return MappingProxyType({key: _freeze(value) for key, value in (values or {}).items()})


def _freeze(value: Any) -> Any:
    """Recursively detach contract metadata from mutable caller-owned values."""
    if isinstance(value, Mapping):
        return _frozen_mapping(value)
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    if isinstance(value, set):
        return frozenset(_freeze(item) for item in value)
    return value


class QualityOutcome(str, Enum):
    ACCEPT = "accept"
    REVIEW = "review"
    ESCALATE = "escalate"


@dataclass(frozen=True)
class SourceDocument:
    sha256: str
    media_type: str = "application/pdf"
    filename: str | None = None
    contract_version: str = CONTRACT_VERSION


@dataclass(frozen=True)
class ProcessingOptions:
    requested_document_type: str | None = None
    requested_policy_type: str | None = None
    force_refresh: bool = False
    metadata: Mapping[str, Any] = field(default_factory=_frozen_mapping)

    def __post_init__(self):
        object.__setattr__(self, "metadata", _frozen_mapping(self.metadata))


@dataclass(frozen=True)
class DocumentRegion:
    page_number: int
    kind: str
    bounds: tuple[float, float, float, float]
    text: str | None = None

    def __post_init__(self):
        object.__setattr__(self, "bounds", tuple(self.bounds))


@dataclass(frozen=True)
class DocumentPage:
    number: int
    width: float | None = None
    height: float | None = None
    regions: tuple[DocumentRegion, ...] = ()

    def __post_init__(self):
        object.__setattr__(self, "regions", tuple(self.regions))


@dataclass(frozen=True)
class DocumentRepresentation:
    source: SourceDocument
    pages: tuple[DocumentPage, ...] = ()
    provider_metadata: Mapping[str, Any] = field(default_factory=_frozen_mapping)

    def __post_init__(self):
        object.__setattr__(self, "pages", tuple(self.pages))
        object.__setattr__(self, "provider_metadata", _frozen_mapping(self.provider_metadata))


@dataclass(frozen=True)
class ProcessingBudget:
    max_cost_usd: float | None = None
    max_latency_seconds: float | None = None
    max_attempts: int | None = None


@dataclass(frozen=True)
class ExtractionContext:
    source: SourceDocument
    options: ProcessingOptions = field(default_factory=ProcessingOptions)
    correlation_id: str | None = None


@dataclass(frozen=True)
class ExtractionPlan:
    document_type: str | None = None
    policy_type: str | None = None
    extractor_ids: tuple[str, ...] = ()
    budget: ProcessingBudget = field(default_factory=ProcessingBudget)

    def __post_init__(self):
        object.__setattr__(self, "extractor_ids", tuple(self.extractor_ids))


@dataclass(frozen=True)
class FieldCandidate:
    field_name: str
    value: Any
    producer_id: str
    evidence_refs: tuple[str, ...] = ()

    def __post_init__(self):
        object.__setattr__(self, "value", _freeze(self.value))
        object.__setattr__(self, "evidence_refs", tuple(self.evidence_refs))


@dataclass(frozen=True)
class CandidateValidation:
    candidate: FieldCandidate
    valid: bool
    reason_code: str | None = None


@dataclass(frozen=True)
class FieldResolution:
    field_name: str
    selected: FieldCandidate | None = None
    reason_code: str | None = None


@dataclass(frozen=True)
class QualityDecision:
    outcome: QualityOutcome
    reason_code: str


@dataclass(frozen=True)
class BaselineAttempt:
    """Opaque result of a legacy baseline invocation; never canonical truth."""
    data: Mapping[str, Any] | None
    usage_metadata: Mapping[str, Any]
    error_message: str | None
    authoritative: bool = False

    def __post_init__(self):
        object.__setattr__(self, "data", None if self.data is None else _frozen_mapping(self.data))
        object.__setattr__(self, "usage_metadata", _frozen_mapping(self.usage_metadata))


class DocumentProcessor(Protocol):
    def process(self, source: SourceDocument, options: ProcessingOptions) -> DocumentRepresentation: ...


class DocumentExtractor(Protocol):
    def supports(self, plan: ExtractionPlan) -> bool: ...
    def extract(self, representation: DocumentRepresentation, plan: ExtractionPlan) -> tuple[FieldCandidate, ...]: ...


class CandidateValidator(Protocol):
    def validate(self, candidate: FieldCandidate) -> CandidateValidation: ...


class CandidateResolver(Protocol):
    def resolve(self, candidates: tuple[CandidateValidation, ...]) -> tuple[FieldResolution, ...]: ...


class QualityGate(Protocol):
    def decide(self, resolutions: tuple[FieldResolution, ...]) -> QualityDecision: ...
