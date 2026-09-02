"""Tiny public entry for PDF extraction.

``process_pdf`` is the test/script facade. Production jobs go through
``ExtractionService``, which also calls this helper with an injected session.
"""

from __future__ import annotations

from typing import Optional

from core.database import get_db_engine, get_session

from .pipeline import ExtractionPipeline


def process_pdf(
    file_bytes,
    api_key,
    status_callback=None,
    force_refresh: bool = False,
    user_policy_type: Optional[str] = None,
    user_document_type: Optional[str] = None,
    correlation_id: Optional[str] = None,
    session=None,
):
    owns_session = session is None
    if session is None:
        session = get_session(get_db_engine())
    try:
        pipeline = ExtractionPipeline(api_key=api_key, session=session)
        return pipeline.run(
            file_bytes,
            status_callback,
            force_refresh=force_refresh,
            user_policy_type=user_policy_type,
            user_document_type=user_document_type,
            correlation_id=correlation_id,
        )
    finally:
        if owns_session:
            session.close()
