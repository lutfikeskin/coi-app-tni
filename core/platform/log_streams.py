"""Send informational logs to stdout and warnings/errors to stderr.

Hosting platforms such as Railway label every stderr line as an error, so
routing by level keeps INFO lines from showing up as errors. Used by the
loguru sink (core.logger), Celery (worker.celery_app), and uvicorn
(deploy/uvicorn-logging.json).
"""

from __future__ import annotations

import logging
import sys


class BelowWarningFilter(logging.Filter):
    """Pass only records below WARNING."""

    def filter(self, record: logging.LogRecord) -> bool:
        return record.levelno < logging.WARNING


def route_stream_handlers(logger: logging.Logger) -> None:
    """Split each stderr stream handler on ``logger`` into stdout and stderr parts.

    File handlers and handlers already writing to stdout are left alone.
    """
    for handler in list(logger.handlers):
        if type(handler) is not logging.StreamHandler or handler.stream not in (
            sys.stderr,
            sys.__stderr__,
        ):
            continue
        info = logging.StreamHandler(sys.stdout)
        info.setFormatter(handler.formatter)
        info.setLevel(handler.level)
        info.addFilter(BelowWarningFilter())
        problems = logging.StreamHandler(sys.stderr)
        problems.setFormatter(handler.formatter)
        problems.setLevel(max(handler.level, logging.WARNING))
        logger.removeHandler(handler)
        logger.addHandler(info)
        logger.addHandler(problems)
