"""Production composition root for document extraction."""

from __future__ import annotations

from core.application.usage_service import UsageService
from core.database import get_db_engine, get_session

from .extraction_contract import EXTRACTION_PROVIDER
from .gemini_transport import GeminiTransport
from .openai_transport import OpenAITransport
from .pipeline import ExtractionPipeline


def process_pdf(
    file_bytes,
    api_key,
    status_callback=None,
    force_refresh: bool = False,
    user_policy_type: str | None = None,
    user_document_type: str | None = None,
    correlation_id: str | None = None,
    session=None,
    actor_user_id: int | None = None,
):
    """Compose the configured provider and run the extraction pipeline."""
    owns_session = session is None
    if session is None:
        session = get_session(get_db_engine())
    try:
        usage_service = UsageService(session)
        transport = OpenAITransport if EXTRACTION_PROVIDER == "openai" else GeminiTransport
        provider = transport(
            api_key=api_key,
            usage_service=usage_service,
            session_factory=lambda: get_session(session.get_bind()),
        )
        pipeline = ExtractionPipeline(
            session=session,
            provider=provider,
            usage_service=usage_service,
        )
        return pipeline.run(
            file_bytes,
            status_callback,
            force_refresh=force_refresh,
            user_policy_type=user_policy_type,
            user_document_type=user_document_type,
            correlation_id=correlation_id,
            actor_user_id=actor_user_id,
        )
    finally:
        if owns_session:
            session.close()


__all__ = ["process_pdf"]
