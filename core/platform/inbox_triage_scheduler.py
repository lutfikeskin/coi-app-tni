"""Run an inbox triage check from the admin page's Check now button."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.application.inbox_triage import PollResult
    from core.platform.runtime import AppRuntime

logger = logging.getLogger(__name__)


def check_inbox_now(app_runtime: AppRuntime) -> PollResult | None:
    """Queue a check on the worker when jobs go to Celery; else check inline.

    Returns None when the check was queued, so the page says it is running.
    """

    from core.application.job_dispatch import CeleryJobDispatcher

    if isinstance(app_runtime.job_dispatcher(), CeleryJobDispatcher):
        from worker.tasks import inbox_triage_poll

        inbox_triage_poll.apply_async(retry=False)
        return None
    return app_runtime.inbox_triage().poll_once()
