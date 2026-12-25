"""Production composition root for document extraction.

``process_pdf`` runs the library's public ``Extractor`` with the application's hooks
(Milestone 4 of the extraction library ExecPlan) and converts its result back to the
``(data, usage, error)`` tuple the application has always received. The runner is
still the application's subclass (``modules.extraction.pipeline.ExtractionPipeline``):
it reads PDFs through the application's sandbox, uses the local result cache and
records the acting user. Error strings are the runner's own, unchanged: a library
error's ``str()`` is exactly the runner's string, and the two expected REVIEW outcomes
map back to theirs.
"""

from __future__ import annotations

import dataclasses
from typing import Any

from core.application.usage_service import UsageService
from core.database import get_db_engine, get_session
from core.logger import logger
from policyextract.api import (
    OUTPUT_TRUNCATED_ERROR,
    PARSE_ERROR,
    PROVIDER_REFUSED_ERROR,
    UNKNOWN_POLICY_TYPE_ERROR,
    Extractor,
)
from policyextract.errors import ExtractionError
from policyextract.pdf.sandbox import SandboxedPdf
from policyextract.result import (
    EXTRACTION_PARSE_ERROR_REASON_CODE,
    OUTPUT_TRUNCATED_REASON_CODE,
    PROVIDER_REFUSED_REASON_CODE,
    UNKNOWN_POLICY_TYPE_REASON_CODE,
    ExtractionResult,
)

from .gemini_transport import GeminiTransport
from .host_config import app_extractor_config
from .host_hooks import DatabaseRunObserver, DatabaseUsageMeter
from .pipeline import ExtractionPipeline

__all__ = ["process_pdf"]

# The non-extractable outcomes that stand for a runner error string, and that string.
_REVIEW_ERRORS = {
    EXTRACTION_PARSE_ERROR_REASON_CODE: PARSE_ERROR,
    UNKNOWN_POLICY_TYPE_REASON_CODE: UNKNOWN_POLICY_TYPE_ERROR,
    OUTPUT_TRUNCATED_REASON_CODE: OUTPUT_TRUNCATED_ERROR,
    PROVIDER_REFUSED_REASON_CODE: PROVIDER_REFUSED_ERROR,
}


class _ProcessPdfExtractor(Extractor):
    """An ``Extractor`` for one ``process_pdf`` call, running the application's runner.

    It passes the acting user and the pre-read document to the runner and keeps the
    runner's ``(data, usage, error)`` in ``returned``: the usage dictionary is what
    the application stores, and ``Usage`` carries only part of it. Built per call, so
    this per-call state is never shared.
    """

    def __init__(
        self,
        provider,
        *,
        session,
        usage_service: UsageService,
        actor_user_id: int | None,
        pdf_document: SandboxedPdf | None,
        **hooks: Any,
    ):
        super().__init__(provider, **hooks)
        self._session = session
        self._usage_service = usage_service
        self._actor_user_id = actor_user_id
        self._pdf_document = pdf_document
        self.returned: tuple[dict | None, dict | None, str | None] | None = None

    def _new_pipeline(self, provider):
        # Looked up at call time, so a test that patches entry.ExtractionPipeline
        # sees its replacement.
        return ExtractionPipeline(
            session=self._session,
            provider=provider,
            usage_service=self._usage_service,
            config=self._config,
            usage_meter=self._usage_meter,
            observer=self._observer,
        )

    def _run_pipeline(self, pipeline, pdf_bytes, progress, **options):
        self.returned = pipeline.run(
            pdf_bytes,
            progress,
            actor_user_id=self._actor_user_id,
            pdf_document=self._pdf_document,
            **options,
        )
        return self.returned


def _pipeline_return(
    result: ExtractionResult, returned: tuple[dict | None, dict | None, str | None]
) -> tuple[dict | None, dict | None, str | None]:
    """The ``(data, usage, error)`` tuple of a result ``extract`` returned."""
    data, usage, _error = returned
    if not result.extractable and result.findings:
        error = _REVIEW_ERRORS.get(result.findings[0].code)
        if error is not None:
            return None, usage, error
    # The result's payload is the runner's data dictionary itself; data that is not
    # a dictionary (the result's payload is then empty) is returned as the runner
    # gave it.
    return (result.payload if isinstance(data, dict) else data), usage, None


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
    pdf_document: SandboxedPdf | None = None,
):
    """Extract one PDF with the configured provider; returns ``(data, usage, error)``."""
    owns_session = session is None
    if session is None:
        session = get_session(get_db_engine())
    try:
        usage_service = UsageService(session)
        provider = GeminiTransport(
            api_key=api_key,
            usage_service=usage_service,
            session_factory=lambda: get_session(session.get_bind()),
        )
        app_config = app_extractor_config()
        config = dataclasses.replace(
            app_config,
            allow_unevaluated_routes=True,
            # The application never refused a PDF by size here: uploads are capped
            # earlier (WEB_EXTRACTION_UPLOAD_MAX_BYTES, up to 100 MB) and the
            # evaluation runner reads corpus files directly. So the Extractor's own
            # cap is raised to this call's size and never refuses it.
            max_file_bytes=max(app_config.max_file_bytes, len(file_bytes)),
        )
        extractor = _ProcessPdfExtractor(
            provider,
            session=session,
            usage_service=usage_service,
            actor_user_id=actor_user_id,
            pdf_document=pdf_document,
            config=config,
            usage_meter=DatabaseUsageMeter(usage_service),
            observer=DatabaseRunObserver(session, reraise=config.reraise),
        )
        try:
            result = extractor.extract(
                file_bytes,
                product=user_policy_type,
                document_type=user_document_type,
                force_refresh=force_refresh,
                correlation_id=correlation_id,
                progress=status_callback,
            )
        except ExtractionError as exc:
            if extractor.returned is None:
                raise
            if str(exc) == extractor.returned[2]:
                # The library error for the runner's own error string.
                return None, extractor.returned[1], str(exc)
            # A library error raised while building the typed result.
            failure: Exception = exc
        except config.reraise:
            # The worker's soft time limit stays a terminal signal for the job.
            raise
        except Exception as exc:
            if extractor.returned is None:
                raise
            failure = exc
        else:
            return _pipeline_return(result, extractor.returned)
        # The runner finished, but building the typed result failed. The application
        # reads only the runner's tuple, so that run must not fail.
        logger.warning(f"Extraction result fields not built: {type(failure).__name__}")
        return extractor.returned
    finally:
        if owns_session:
            session.close()
