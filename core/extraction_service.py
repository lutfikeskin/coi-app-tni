"""Shared extraction entry point for UI and integration callers."""

from typing import Callable, Optional

from core.application.document_core_shadow import (
    DocumentCoreShadowOutcome,
    observe_document_core_shadow,
)
from modules.extraction.pipeline import process_pdf


class ExtractionService:
    def __init__(
        self,
        session,
        *,
        document_core_mode: str = "disabled",
        shadow_runner: Callable[[bytes], DocumentCoreShadowOutcome] = observe_document_core_shadow,
    ):
        self.session = session
        self.document_core_mode = document_core_mode
        self._shadow_runner = shadow_runner

    def process_pdf(
        self,
        file_bytes,
        api_key,
        status_callback=None,
        force_refresh: bool = False,
        user_policy_type: Optional[str] = None,
        correlation_id: Optional[str] = None,
    ):
        baseline_result = process_pdf(
            file_bytes,
            api_key,
            status_callback=status_callback,
            force_refresh=force_refresh,
            user_policy_type=user_policy_type,
            correlation_id=correlation_id,
            session=self.session,
        )
        if self.document_core_mode == "shadow" and _baseline_succeeded(baseline_result):
            try:
                self._shadow_runner(file_bytes)
            except Exception:
                # The production runner contains its own failures. This additional
                # boundary preserves the baseline tuple for any injected runner too.
                pass
        return baseline_result


def _baseline_succeeded(result: object) -> bool:
    """Only a normal three-tuple with no error can trigger post-baseline shadowing."""

    return isinstance(result, tuple) and len(result) == 3 and result[2] is None
