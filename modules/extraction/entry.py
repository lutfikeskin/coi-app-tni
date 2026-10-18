"""Production composition root for document extraction."""

from __future__ import annotations

import os
from contextlib import suppress

from core.application.usage_service import UsageService
from core.database import get_db_engine, get_session
from core.extraction_contract import ExtractionModelConfig, get_extraction_config
from core.platform.pdf_sandbox import SandboxedPdf

from .gemini_transport import GeminiTransport
from .openai_transport import OpenAITransport
from .pipeline import ExtractionPipeline


def process_pdf(
    file_bytes,
    api_key=None,
    status_callback=None,
    force_refresh: bool = False,
    user_policy_type: str | None = None,
    user_document_type: str | None = None,
    correlation_id: str | None = None,
    session=None,
    actor_user_id: int | None = None,
    pdf_document: SandboxedPdf | None = None,
    model_config: ExtractionModelConfig | None = None,
):
    """Compose the configured provider and run the extraction pipeline."""
    config = model_config or get_extraction_config()
    for model in (config.routing_model, config.extraction_model):
        UsageService.pricing_for(model)
    key = (api_key if api_key is not None else os.environ.get(config.api_key_env_var, "")).strip()
    if not key:
        raise ValueError(f"{config.api_key_env_var} is required for extraction")
    owns_session = session is None
    if session is None:
        session = get_session(get_db_engine())
    provider = None
    try:
        usage_service = UsageService(session)
        provider_class = OpenAITransport if config.provider == "openai" else GeminiTransport
        provider_options = (
            {"pdf_detail": config.pdf_detail}
            if config.provider == "openai"
            else {"cache_mode": config.gemini_cache_mode}
        )
        provider = provider_class(
            api_key=key,
            usage_service=usage_service,
            session_factory=lambda: get_session(session.get_bind()),
            **provider_options,
        )
        pipeline = ExtractionPipeline(
            session=session,
            provider=provider,
            usage_service=usage_service,
            model_config=config,
        )
        return pipeline.run(
            file_bytes,
            status_callback,
            force_refresh=force_refresh,
            user_policy_type=user_policy_type,
            user_document_type=user_document_type,
            correlation_id=correlation_id,
            actor_user_id=actor_user_id,
            pdf_document=pdf_document,
        )
    finally:
        close = getattr(provider, "close", None)
        if callable(close):
            with suppress(Exception):
                close()
        if owns_session:
            session.close()


__all__ = ["process_pdf"]
