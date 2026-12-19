"""The library's one logger.

Library code logs through the standard ``logging`` module under the name
``policyextract`` and configures no handlers, levels or propagation; the host decides
where the lines go. The application forwards them to loguru in ``core/logger.py``.

``log_event`` writes one structured event as a JSON line on that logger. It is the
same function as the application's ``core.telemetry.log_event`` (same payload, same
redaction, same levels) on the library logger instead of loguru.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from policyextract._redaction import redact_payload, redact_value

__all__ = ["LOGGER_NAME", "log_event", "logger"]

LOGGER_NAME = "policyextract"
logger = logging.getLogger(LOGGER_NAME)


def log_event(
    event_name: str,
    *,
    level: str = "info",
    correlation_id: str | None = None,
    status: str | None = None,
    message: str | None = None,
    duration_ms: int | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"event": event_name}
    if correlation_id:
        payload["correlation_id"] = correlation_id
    if status:
        payload["status"] = status
    if duration_ms is not None:
        payload["duration_ms"] = duration_ms
    if message:
        # Free-text redaction, then the generic identifier fallback the message
        # always had (it masks a whole identifier-like message such as
        # "Policy A1234 failed", which no free-text pattern recognizes).
        payload["message"] = redact_value(redact_value(message, key="message"))
    if metadata:
        payload["metadata"] = redact_payload(metadata)

    log_line = json.dumps(payload, sort_keys=True, default=str)
    getattr(logger, level.lower(), logger.info)(log_line)
    return payload
