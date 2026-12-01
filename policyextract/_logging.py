"""The library's one logger.

Library code logs through the standard ``logging`` module under the name
``policyextract`` and configures no handlers, levels or propagation; the host decides
where the lines go. The application forwards them to loguru in ``core/logger.py``.
"""

from __future__ import annotations

import logging

__all__ = ["LOGGER_NAME", "logger"]

LOGGER_NAME = "policyextract"
logger = logging.getLogger(LOGGER_NAME)
