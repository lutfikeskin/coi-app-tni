"""Shared extraction entry point for UI and integration callers."""

from typing import Optional

from modules.extraction.pipeline import process_pdf


class ExtractionService:
    def __init__(self, session):
        self.session = session

    def process_pdf(
        self,
        file_bytes,
        api_key,
        status_callback=None,
        force_refresh: bool = False,
        user_policy_type: Optional[str] = None,
        user_document_type: Optional[str] = None,
        correlation_id: Optional[str] = None,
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
        )
