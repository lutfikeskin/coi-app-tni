"""Gemini adapter for extraction structured generation and context lifecycle.

All Gemini SDK request/response objects are deliberately confined to this
module.  Extraction orchestration receives only the neutral contracts from
``provider.py`` and opaque references for uploaded documents and caches.
Budget, usage accounting and retries live in ``metered_transport.py``.
"""

from __future__ import annotations

import os
import tempfile
import time
import uuid
from collections.abc import Callable
from typing import Any

from google import genai
from google.genai import types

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

_DELETE_MAX_RETRIES = 2
_DELETE_RETRY_BACKOFF_SECONDS = 0.5


class GeminiTransportError(ExtractionTransportError):
    """A Gemini request was refused by the budget guard or ran out of retries."""


class GeminiTransport(MeteredTransport):
    """Translate the neutral extraction boundary to the Gemini SDK.

    ``client`` is an injection seam for offline tests.  Production callers
    provide ``api_key`` and the adapter constructs the SDK client itself.
    Native file objects remain in an adapter-owned map and are addressed by
    opaque references everywhere else in the extraction runtime.
    """

    transport_error = GeminiTransportError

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
            # Every upload/generate/delete call inherits this deadline, so a
            # stalled provider cannot hold a worker past the task time limit.
            client = genai.Client(
                api_key=api_key,
                http_options=types.HttpOptions(timeout=int(timeout_seconds * 1000)),
            )

        super().__init__(usage_service, session_factory=session_factory)
        self._client = client
        self._documents: dict[str, Any] = {}

    @staticmethod
    def _new_reference(prefix: str) -> str:
        return f"{prefix}_{uuid.uuid4().hex}"

    def upload_document(self, file_bytes: bytes) -> OpaqueDocumentReference:
        """Upload bytes and return an opaque adapter-owned document reference."""
        with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
            tmp.write(file_bytes)
            tmp_path = tmp.name
        try:
            uploaded_file = self._client.files.upload(file=tmp_path)
        finally:
            os.remove(tmp_path)

        reference = OpaqueDocumentReference(self._new_reference("document"))
        self._documents[reference.token] = uploaded_file
        return reference

    def delete_document(self, document: DocumentReference) -> None:
        """Delete a temporary remote file, then discard its adapter reference.

        The reference is dropped only after the provider confirms deletion so a
        failed cleanup keeps the file id available for a later sweep. Retryable
        provider errors get two more attempts with a short backoff.
        """
        sdk_file = self._documents.get(document.token)
        if sdk_file is None:
            return
        attempt = 0
        while True:
            try:
                self._client.files.delete(name=sdk_file.name)
                break
            except Exception as exc:
                if attempt >= _DELETE_MAX_RETRIES or not self._is_retryable_error(exc):
                    raise
                time.sleep(_DELETE_RETRY_BACKOFF_SECONDS * (attempt + 1))
                attempt += 1
        self._documents.pop(document.token, None)

    def provider_file_name(self, document: DocumentReference) -> str | None:
        """Return the provider's file id for a still-held reference, or None.

        This is the SDK resource name (``files/...``), never document content;
        the pipeline logs it when cleanup fails so the file can be swept.
        """
        sdk_file = self._documents.get(document.token)
        if sdk_file is None:
            return None
        name = getattr(sdk_file, "name", None)
        return str(name)[:120] if name else None

    def _is_retryable_error(self, exc: Exception) -> bool:
        # The SDK surfaces the HTTP client's deadline as e.g. httpx.ReadTimeout
        # whose text may not contain "timeout"; match the class name as well.
        msg = f"{type(exc).__name__} {exc}".lower()
        markers = [
            "429",
            "rate limit",
            "resource exhausted",
            "timeout",
            "timed out",
            "temporarily unavailable",
            "internal error",
            "503",
            "500",
        ]
        return any(m in msg for m in markers)

    def _sdk_request_parts(
        self, request: StructuredGenerationRequest
    ) -> tuple[list[Any], types.GenerateContentConfig]:
        config = types.GenerateContentConfig(
            response_mime_type=request.response_mime_type,
            response_schema=self._thaw(request.response_schema),
            thinking_config=types.ThinkingConfig(thinking_level=request.thinking_level),
            max_output_tokens=GEMINI_MAX_OUTPUT_TOKENS,
        )
        # The baseline deliberately forces deterministic generation in the
        # adapter, regardless of any caller-facing request construction.
        config.temperature = 0.0
        # Same instruction the former per-document context cache carried, so
        # removing that cache does not change what the model is told.
        config.system_instruction = SYSTEM_INSTRUCTION

        contents: list[Any] = []
        if request.document is not None:
            contents.append(self._documents[request.document.token])
        contents.append(request.prompt)
        return contents, config

    @staticmethod
    def _neutral_usage(usage_metadata: Any) -> TokenUsage | None:
        if not usage_metadata:
            return None
        return TokenUsage(
            input_tokens=getattr(usage_metadata, "prompt_token_count", 0) or 0,
            cached_input_tokens=getattr(usage_metadata, "cached_content_token_count", 0) or 0,
            output_tokens=getattr(usage_metadata, "candidates_token_count", 0) or 0,
            total_tokens=getattr(usage_metadata, "total_token_count", 0) or 0,
        )

    def _prepare_call(self, request: StructuredGenerationRequest) -> Callable[[], Any]:
        contents, config = self._sdk_request_parts(request)
        return lambda: self._client.models.generate_content(
            model=request.model,
            contents=contents,
            config=config,
        )

    def _response_usage(self, response: Any) -> TokenUsage | None:
        return self._neutral_usage(getattr(response, "usage_metadata", None))

    def _response_text(self, response: Any) -> str:
        return getattr(response, "text", "") or ""

    def _response_id(self, response: Any) -> str | None:
        provider_request_id = getattr(response, "response_id", None)
        return provider_request_id if isinstance(provider_request_id, str) else None


__all__ = ["GeminiTransport", "GeminiTransportError"]
