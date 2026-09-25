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


if (os.environ.get("SERVICE_ROLE") or "").strip():
    # web/worker/scheduler: INFO to stdout and WARNING+ to stderr, so hosts that
    # treat stderr as errors (Railway) label lines correctly. See
    # core/platform/log_streams.py.
    logger.add(
        sys.stdout,
        format=_CONSOLE_FORMAT,
        level="INFO",
        filter=lambda record: record["level"].no < _WARNING_NO,
    )
    logger.add(sys.stderr, format=_CONSOLE_FORMAT, level="WARNING")
else:
    # CLI scripts print JSON reports on stdout; keep all logs on stderr.
    logger.add(sys.stderr, format=_CONSOLE_FORMAT, level="INFO")

logger.add(
    os.path.join(LOG_DIR, "app.log"),
    rotation="10 MB",
    retention="10 days",
    level="DEBUG",
    format="{time:YYYY-MM-DD HH:mm:ss} | {level: <8} | {name}:{function}:{line} - {message}",
)

__all__ = ["logger"]
