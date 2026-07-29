import sys
from loguru import logger
import os
import tempfile


def resolve_log_dir() -> str:
    """Return a writable, ephemeral log directory for container runtimes."""
    return os.environ.get("APP_LOG_DIR") or os.path.join(
        tempfile.gettempdir(), "coi-app-logs"
    )


LOG_DIR = resolve_log_dir()
os.makedirs(LOG_DIR, exist_ok=True)

logger.remove()

logger.add(
    sys.stderr,
    format="<green>{time:YYYY-MM-DD HH:mm:ss}</green> | <level>{level: <8}</level> | <cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> - <level>{message}</level>",
    level="INFO"
)

logger.add(
    os.path.join(LOG_DIR, "app.log"),
    rotation="10 MB",
    retention="10 days",
    level="DEBUG",
    format="{time:YYYY-MM-DD HH:mm:ss} | {level: <8} | {name}:{function}:{line} - {message}"
)

__all__ = ["logger"]
