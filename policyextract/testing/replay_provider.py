"""A provider fake that replays recorded structured responses by request type.

``ReplayProvider`` implements every method of the extraction provider boundary
(``policyextract.providers.base.ExtractionProvider``) with no network, SDK or
clock: the same responses always produce the same pipeline output.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from policyextract.providers.base import (
    OpaqueDocumentReference,
    StructuredGenerationRequest,
    StructuredGenerationResult,
    TokenUsage,
)

REPLAY_DOCUMENT_TOKEN = "replay-doc-1"
REPLAY_TOKEN_USAGE = TokenUsage(input_tokens=1000, output_tokens=200, total_tokens=1200)
REPLAY_LATENCY_MS = 5


class ReplayProvider:
    """Return recorded response texts, in order, for each ``request_type``.

    ``responses`` maps a request type (for example ``"universal_one_shot"``,
    ``"coi_summary"``, ``"classification"`` or ``"targeted_verification"``) to
    the response texts to return for successive requests of that type. A
    request whose type has no response left is recorded in ``unexpected`` and
    raises ``AssertionError`` naming the type. The pipeline may catch that
    error (for example on targeted verification), so callers must check that
    ``unexpected`` is empty rather than rely on the exception.
    """

    provider_name = "replay"

    def __init__(self, responses: Mapping[str, Sequence[str | StructuredGenerationResult]]):
        self._responses: dict[str, list[str | StructuredGenerationResult]] = {
            request_type: list(texts) for request_type, texts in responses.items()
        }
        self.requests: list[StructuredGenerationRequest] = []
        self.uploaded: list[bytes] = []
        self.deleted: list[OpaqueDocumentReference] = []
        self.unexpected: list[str] = []

    def generate_structured(
        self, request: StructuredGenerationRequest
    ) -> StructuredGenerationResult:
        self.requests.append(request)
        remaining = self._responses.get(request.request_type) or []
        if not remaining:
            self.unexpected.append(request.request_type)
            raise AssertionError(
                f"ReplayProvider has no recorded response for request_type={request.request_type!r}"
            )
        item = remaining.pop(0)
        if isinstance(item, StructuredGenerationResult):
            return StructuredGenerationResult(
                text=item.text,
                usage=item.usage if item.usage is not None else REPLAY_TOKEN_USAGE,
                provider_request_id=item.provider_request_id,
                model=item.model or request.model,
                latency_ms=item.latency_ms if item.latency_ms is not None else REPLAY_LATENCY_MS,
                finish_reason=item.finish_reason,
                block_reason=item.block_reason,
                model_version=item.model_version,
            )
        return StructuredGenerationResult(
            text=item,
            usage=REPLAY_TOKEN_USAGE,
            model=request.model,
            latency_ms=REPLAY_LATENCY_MS,
            finish_reason="STOP",
        )

    def upload_document(self, file_bytes: bytes) -> OpaqueDocumentReference:
        self.uploaded.append(bytes(file_bytes))
        return OpaqueDocumentReference(REPLAY_DOCUMENT_TOKEN)

    def delete_document(self, document: OpaqueDocumentReference) -> None:
        self.deleted.append(document)

    def retries_for(self, correlation_id: str) -> int:
        return 0

    def last_call_retries(self) -> int:
        return 0

    def unused_responses(self) -> dict[str, int]:
        """Request types that still hold recorded responses, with their counts."""
        return {
            request_type: len(texts) for request_type, texts in self._responses.items() if texts
        }


__all__ = [
    "REPLAY_DOCUMENT_TOKEN",
    "REPLAY_LATENCY_MS",
    "REPLAY_TOKEN_USAGE",
    "ReplayProvider",
]
