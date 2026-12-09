"""The application's extraction pipeline: the library runner wired to the app's hooks.

The runner lives in ``policyextract.pipeline.runner``. This partial shim keeps the
application's constructor, ``ExtractionPipeline(session, *, provider, usage_service)``,
and ``run(..., actor_user_id=...)``, and wires in the application's parts: the
configuration from ``app_extractor_config()`` (the Celery soft time limit included),
the database run observer, the usage service's pricing, the sandboxed PDF reader of
``modules.extraction.pdf_ops`` and the local ``ExtractionCache``. It also keeps the
``process_pdf`` compatibility wrapper.
Remove in Milestone 9 of the extraction library ExecPlan.
"""

from __future__ import annotations

from core.application.usage_service import UsageService
from core.platform.pdf_sandbox import SandboxedPdf
from policyextract._util.ids import new_correlation_id
from policyextract.config import ExtractorConfig
from policyextract.hooks import RunObserver, UsageMeter
from policyextract.pipeline import runner
from policyextract.pipeline.cache_keys import extraction_result_cache_scope
from policyextract.providers.base import ExtractionProvider

from .extraction_local_cache import ExtractionCache
from .host_config import SoftTimeLimitExceeded, app_extractor_config
from .host_hooks import DatabaseRunObserver, DatabaseUsageMeter
from .pdf_ops import PdfProcessor

__all__ = [
    "ExtractionCache",
    "ExtractionPipeline",
    "PdfProcessor",
    "SoftTimeLimitExceeded",
    "extraction_result_cache_scope",
    "new_correlation_id",
    "process_pdf",
]


class ExtractionPipeline(runner.ExtractionPipeline):
    """The library runner with the application's observer, meter, config, reader and cache."""

    def __init__(
        self,
        session,
        *,
        provider: ExtractionProvider,
        usage_service: UsageService | None = None,
        config: ExtractorConfig | None = None,
        usage_meter: UsageMeter | None = None,
        observer: RunObserver | None = None,
    ):
        # ``config``, ``usage_meter`` and ``observer`` are given by ``entry.process_pdf``,
        # which builds them once for its ``Extractor``; left out, they are the
        # application's own, built here exactly as before.
        self.session = session
        self.usage_service = usage_service or UsageService(self.session)
        if config is None:
            config = app_extractor_config()
        if usage_meter is None:
            usage_meter = DatabaseUsageMeter(self.usage_service)
        if observer is None:
            observer = DatabaseRunObserver(session, reraise=config.reraise)
        super().__init__(
            provider,
            usage_meter=usage_meter,
            observer=observer,
            config=config,
        )

    def run(
        self,
        file_bytes: bytes,
        status_callback=None,
        force_refresh: bool = False,
        user_policy_type: str | None = None,
        user_document_type: str | None = None,
        correlation_id: str | None = None,
        actor_user_id: int | None = None,
        pdf_document: SandboxedPdf | None = None,
    ) -> tuple[dict | None, dict, str | None]:
        return super().run(
            file_bytes,
            status_callback,
            force_refresh=force_refresh,
            user_policy_type=user_policy_type,
            user_document_type=user_document_type,
            correlation_id=correlation_id,
            actor_ref=None if actor_user_id is None else str(actor_user_id),
            pdf_document=pdf_document,
        )

    def _open_pdf(self, file_bytes: bytes, pdf_document: SandboxedPdf | None):
        # Looked up here at call time: the application's sandboxed reader and errors.
        return PdfProcessor(file_bytes, document=pdf_document)

    def _open_result_cache(self):
        return ExtractionCache()

    def _cache_get(self, cache, file_hash: str, scope: str):
        return cache.get(file_hash, scope)

    def _cache_put(self, cache, file_hash: str, scope: str, result: dict) -> None:
        cache.save(file_hash, result, scope)


def process_pdf(
    file_bytes,
    api_key,
    status_callback=None,
    force_refresh: bool = False,
    user_policy_type: str | None = None,
    user_document_type: str | None = None,
    correlation_id: str | None = None,
    session=None,
):
    """Compatibility entry point; provider composition lives in ``entry.py``."""
    from .entry import process_pdf as composed_process_pdf

    return composed_process_pdf(
        file_bytes,
        api_key,
        status_callback=status_callback,
        force_refresh=force_refresh,
        user_policy_type=user_policy_type,
        user_document_type=user_document_type,
        correlation_id=correlation_id,
        session=session,
    )
