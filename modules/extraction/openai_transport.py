"""OpenAI adapter for extraction structured generation.

All OpenAI SDK objects stay in this module. The document is sent inline with
each request instead of being uploaded, so no file is kept on the provider's
side and there is nothing to clean up; responses are not stored (``store``
is off). Budget, usage accounting and retries live in ``metered_transport.py``.
"""

from __future__ import annotations

import base64
import json
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

import openai

from core.application.usage_service import UsageService
from core.constants import GEMINI_MAX_OUTPUT_TOKENS
from core.platform.config import gemini_request_timeout_seconds

from .metered_transport import SYSTEM_INSTRUCTION, ExtractionTransportError, MeteredTransport
from .provider import (
    DocumentReference,
    OpaqueDocumentReference,
    StructuredGenerationRequest,
    TokenUsage,
)

# Our thinking levels to OpenAI reasoning effort. OpenAI has no "minimal";
# "none" is its closest setting.
REASONING_EFFORT = {"minimal": "none", "low": "low", "medium": "medium", "high": "high"}

# Strict structured outputs need an object at the root; other roots are
# wrapped in this property and unwrapped before the text is returned.
_WRAPPED_ROOT = "result"

# Keywords copied as they are; anything else in a schema is refused, so a new
# keyword cannot be dropped silently.
_PASSTHROUGH_KEYWORDS = ("enum", "description", "minItems", "maxItems", "minimum", "maximum")

_RETRYABLE_STATUS = {408, 409, 429, 500, 502, 503, 504}


class OpenAITransportError(ExtractionTransportError):
    """An OpenAI request was refused by the budget guard or ran out of retries."""


@dataclass(frozen=True)
class _Reply:
    response: Any
    wrapped: bool


def _nullable(schema: dict) -> dict:
    kind = schema["type"]
    kinds = list(kind) if isinstance(kind, list) else [kind]
    if "null" in kinds:
        return schema
    schema = {**schema, "type": [*kinds, "null"]}
    if "enum" in schema:
        schema["enum"] = [*schema["enum"], None]
    return schema


def _strict(node: Mapping[str, Any]) -> dict:
    remaining = dict(node)
    kind = str(remaining.pop("type", "")).lower()
    nullable = bool(remaining.pop("nullable", False))
    if kind == "object":
        properties = {
            name: _strict(child) for name, child in remaining.pop("properties", {}).items()
        }
        required = set(remaining.pop("required", ()))
        # Strict mode requires every property; one the schema left optional
        # may be null instead of missing.
        for name, child in properties.items():
            if name not in required:
                properties[name] = _nullable(child)
        converted: dict[str, Any] = {
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        }
    elif kind == "array":
        converted = {"type": "array", "items": _strict(remaining.pop("items", {}))}
    elif kind in {"string", "integer", "number", "boolean"}:
        converted = {"type": kind}
    else:
        raise ValueError(f"Unsupported schema type: {kind or 'missing'}")
    for keyword in _PASSTHROUGH_KEYWORDS:
        if keyword in remaining:
            converted[keyword] = remaining.pop(keyword)
    if remaining:
        raise ValueError(f"Unsupported schema keywords: {', '.join(sorted(remaining))}")
    return _nullable(converted) if nullable else converted


def strict_json_schema(schema: Mapping[str, Any]) -> tuple[dict, bool]:
    """Convert an extraction schema to an OpenAI strict JSON schema.

    Returns the schema and whether the original root was wrapped in an
    object (see ``_WRAPPED_ROOT``).
    """
    converted = _strict(schema)
    if converted["type"] == "object":
        return converted, False
    wrapped = {
        "type": "object",
        "properties": {_WRAPPED_ROOT: converted},
        "required": [_WRAPPED_ROOT],
        "additionalProperties": False,
    }
    return wrapped, True


class OpenAITransport(MeteredTransport):
    """Translate the neutral extraction boundary to the OpenAI Responses API.

    ``client`` is an injection seam for offline tests. Production callers
    provide ``api_key`` and the adapter constructs the SDK client itself.
    """

    transport_error = OpenAITransportError

    def __init__(
        self,
        client=None,
        usage_service: UsageService | None = None,
        *,
        api_key: str | None = None,
        session_factory: Callable[[], Any] | None = None,
        request_timeout_seconds: int | None = None,
    ):
        if usage_service is None:
            raise TypeError("usage_service is required")
        if client is None:
            if api_key is None:
                raise TypeError("api_key is required when client is not injected")
            timeout_seconds = (
                request_timeout_seconds
                if request_timeout_seconds is not None
                else gemini_request_timeout_seconds()
            )
            # Retries are ours (with usage accounting), not the SDK's.
            client = openai.OpenAI(api_key=api_key, timeout=timeout_seconds, max_retries=0)

        super().__init__(usage_service, session_factory=session_factory)
        self._client = client
        self._documents: dict[str, bytes] = {}

    def upload_document(self, file_bytes: bytes) -> OpaqueDocumentReference:
        """Hold the bytes for inline use; nothing is sent until a request."""
        reference = OpaqueDocumentReference(f"document_{uuid.uuid4().hex}")
        self._documents[reference.token] = bytes(file_bytes)
        return reference

    def delete_document(self, document: DocumentReference) -> None:
        self._documents.pop(document.token, None)

    def provider_file_name(self, document: DocumentReference) -> str | None:
        # Documents are never stored with the provider.
        return None

    def _is_retryable_error(self, exc: Exception) -> bool:
        if isinstance(exc, (openai.APITimeoutError, openai.APIConnectionError)):
            return True
        return getattr(exc, "status_code", None) in _RETRYABLE_STATUS

    def _request_kwargs(self, request: StructuredGenerationRequest) -> tuple[dict[str, Any], bool]:
        schema, wrapped = strict_json_schema(self._thaw(request.response_schema))
        content: list[dict[str, Any]] = []
        if request.document is not None:
            encoded = base64.b64encode(self._documents[request.document.token]).decode("ascii")
            content.append(
                {
                    "type": "input_file",
                    "filename": "document.pdf",
                    "file_data": f"data:application/pdf;base64,{encoded}",
                }
            )
        content.append({"type": "input_text", "text": request.prompt})
        return {
            "model": request.model,
            "instructions": SYSTEM_INSTRUCTION,
            "input": [{"role": "user", "content": content}],
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": "extraction",
                    "schema": schema,
                    "strict": True,
                }
            },
            "reasoning": {"effort": REASONING_EFFORT.get(request.thinking_level, "none")},
            "temperature": 0.0,
            "max_output_tokens": GEMINI_MAX_OUTPUT_TOKENS,
            "store": False,
        }, wrapped

    def _prepare_call(self, request: StructuredGenerationRequest) -> Callable[[], Any]:
        kwargs, wrapped = self._request_kwargs(request)
        return lambda: _Reply(self._client.responses.create(**kwargs), wrapped)

    def _response_usage(self, response: _Reply) -> TokenUsage | None:
        usage = getattr(response.response, "usage", None)
        if not usage:
            return None
        details = getattr(usage, "input_tokens_details", None)
        return TokenUsage(
            input_tokens=getattr(usage, "input_tokens", 0) or 0,
            cached_input_tokens=getattr(details, "cached_tokens", 0) or 0,
            output_tokens=getattr(usage, "output_tokens", 0) or 0,
            total_tokens=getattr(usage, "total_tokens", 0) or 0,
        )

    def _response_text(self, response: _Reply) -> str:
        text = getattr(response.response, "output_text", "") or ""
        if not response.wrapped:
            return text
        try:
            return json.dumps(json.loads(text)[_WRAPPED_ROOT])
        except (ValueError, TypeError, KeyError):
            # Leave malformed output to the caller's parser, as with Gemini.
            return text

    def _response_id(self, response: _Reply) -> str | None:
        response_id = getattr(response.response, "id", None)
        return response_id if isinstance(response_id, str) else None


__all__ = ["OpenAITransport", "OpenAITransportError", "strict_json_schema"]
