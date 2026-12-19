import logging
import os
import sys
import tempfile

from loguru import logger


def resolve_log_dir() -> str:
    """Return a writable, ephemeral log directory for container runtimes."""
    return os.environ.get("APP_LOG_DIR") or os.path.join(tempfile.gettempdir(), "coi-app-logs")


LOG_DIR = resolve_log_dir()
os.makedirs(LOG_DIR, exist_ok=True)

logger.remove()

_CONSOLE_FORMAT = "<green>{time:YYYY-MM-DD HH:mm:ss}</green> | <level>{level: <8}</level> | <cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> - <level>{message}</level>"
_WARNING_NO = logger.level("WARNING").no
# loguru's diagnose mode prints the value of every variable in each traceback
# line, which puts policy numbers, names and document text into the logs. Every
# sink turns it off; the traceback itself is kept.
_SINK_OPTIONS = {"diagnose": False}


if (os.environ.get("SERVICE_ROLE") or "").strip():
    # web/worker/scheduler: INFO to stdout and WARNING+ to stderr, so hosts that
    # treat stderr as errors (Railway) label lines correctly. See
    # core/platform/log_streams.py.
    logger.add(
        sys.stdout,
        format=_CONSOLE_FORMAT,
        level="INFO",
        filter=lambda record: record["level"].no < _WARNING_NO,
        **_SINK_OPTIONS,
    )
    logger.add(sys.stderr, format=_CONSOLE_FORMAT, level="WARNING", **_SINK_OPTIONS)
else:
    # CLI scripts print JSON reports on stdout; keep all logs on stderr.
    logger.add(sys.stderr, format=_CONSOLE_FORMAT, level="INFO", **_SINK_OPTIONS)

logger.add(
    os.path.join(LOG_DIR, "app.log"),
    rotation="10 MB",
    retention="10 days",
    level="DEBUG",
    format="{time:YYYY-MM-DD HH:mm:ss} | {level: <8} | {name}:{function}:{line} - {message}",
    **_SINK_OPTIONS,
)


# The extraction library (policyextract) logs through the standard logging module
# under one logger and configures no handlers. Forward its records to loguru so they
# reach the sinks above with the same format. The logger stops propagating, or the
# root handlers Celery and the Bitrix bot install would print every line twice.
LIBRARY_LOGGER_NAME = "policyextract"
_LIBRARY_BRIDGE_NAME = "core.logger.policyextract_bridge"


class LibraryLogHandler(logging.Handler):
    """Forward a stdlib log record to loguru, keeping its level and calling site."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            try:
                level: str | int = logger.level(record.levelname).name
            except ValueError:
                level = record.levelno
            # Report the library function that logged, not the logging module or this
            # handler: skip this frame and every frame inside the logging package.
            frame = sys._getframe(1)
            depth = 1
            while frame is not None and frame.f_code.co_filename == logging.__file__:
                frame = frame.f_back
                depth += 1
            # No format arguments, so braces in the message are printed as they are.
            logger.opt(depth=depth, exception=record.exc_info).log(level, record.getMessage())
        except Exception:
            self.handleError(record)


def install_library_log_bridge() -> logging.Handler:
    """Attach the forwarding handler to the library logger, once per process."""
    library_logger = logging.getLogger(LIBRARY_LOGGER_NAME)
    for handler in list(library_logger.handlers):
        if handler.get_name() == _LIBRARY_BRIDGE_NAME:
            library_logger.removeHandler(handler)
    bridge = LibraryLogHandler()
    bridge.set_name(_LIBRARY_BRIDGE_NAME)
    library_logger.addHandler(bridge)
    # Pass every record on; the loguru sinks apply their own levels (app.log is DEBUG).
    library_logger.setLevel(logging.DEBUG)
    library_logger.propagate = False
    # A logging.config call with disable_existing_loggers=True (its default) turns off
    # every logger it does not name; installing the bridge again turns this one back on.
    library_logger.disabled = False
    return bridge


install_library_log_bridge()

__all__ = ["install_library_log_bridge", "logger"]
