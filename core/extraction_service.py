"""Shared extraction entry point for UI and integration callers."""

from core.extraction_contract import ExtractionModelConfig
from modules.extraction.entry import process_pdf


class ExtractionService:
    def __init__(self, session):
        self.session = session

    def process_pdf(
        self,
        file_bytes,
        api_key,
        status_callback=None,
        force_refresh: bool = False,
        user_policy_type: str | None = None,
        user_document_type: str | None = None,
        correlation_id: str | None = None,
        actor_user_id: int | None = None,
        pdf_document=None,
        model_config: ExtractionModelConfig | None = None,
    ):
        return process_pdf(
            file_bytes,
            api_key,
            status_callback=status_callback,
            force_refresh=force_refresh,
            user_policy_type=user_policy_type,
            user_document_type=user_document_type,
            correlation_id=correlation_id,
            session=self.session,
            actor_user_id=actor_user_id,
            pdf_document=pdf_document,
            model_config=model_config,
        )
