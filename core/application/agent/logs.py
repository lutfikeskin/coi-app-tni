"""Exception logging that never records the exception's text.

Database errors quote their bound parameters (a searched name, a VIN, a policy
number, message text), and provider errors can quote request content. The
assistant therefore logs only the exception type and the frames it passed
through.
"""

from __future__ import annotations

import logging
import traceback


def log_failure(logger: logging.Logger, message: str, exc: BaseException, **fields) -> None:
    """Log ``message`` with the exception class and its frames, not its text.

    Frames are file, line and function only; source lines are left out too.
    """

    frames = "\n".join(
        f'  File "{frame.filename}", line {frame.lineno}, in {frame.name}'
        for frame in traceback.extract_tb(exc.__traceback__)
    )
    logger.error("%s: %s\n%s", message, type(exc).__name__, frames, extra=fields or None)
