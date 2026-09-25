"""Local JSON extraction cache and Gemini cached-content bookkeeping."""

import json
import os
import tempfile

from filelock import FileLock

from core.logger import logger

from .cache_version import CACHE_VERSION


def extraction_result_cache_scope(
    user_policy_type: str | None,
    user_document_type: str | None = None,
) -> str:
    """Scope segment for local JSON extraction cache (auto vs manual selection)."""
    if not user_policy_type and not user_document_type:
        return "auto"
    policy = user_policy_type or "auto"
    if user_document_type:
        return f"manual_{policy}_{user_document_type}"
    return f"manual_{policy}"


class ExtractionCache:
    def __init__(self, cache_dir: str | None = None):
        # Railway runs application code from a read-only image layer. Keep this
        # opportunistic cache in the writable temporary filesystem instead of
        # beside the deployed source. It is deliberately ephemeral: extraction
        # artifacts and review data remain in their durable stores.
        self.cache_dir = (
            cache_dir
            or os.environ.get("EXTRACTION_CACHE_DIR")
            or os.path.join(tempfile.gettempdir(), "coi-extraction-cache")
        )
        self.index_file = os.path.join(self.cache_dir, "index.json")
        self._lock_file = f"{self.index_file}.lock"
        self._ensure_cache_exists()

    def _ensure_cache_exists(self):
        if not os.path.exists(self.cache_dir):
            os.makedirs(self.cache_dir, exist_ok=True)
        if not os.path.exists(self.index_file):
            self._atomic_write(self.index_file, {})

    def _lock(self):
        return FileLock(self._lock_file, timeout=5)

    @staticmethod
    def _atomic_write(path: str, data: dict) -> None:
        directory = os.path.dirname(path) or "."
        fd, tmp_path = tempfile.mkstemp(prefix=".tmp_extract_", suffix=".json", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, path)
        finally:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)

    def _read_index(self) -> dict:
        try:
            with open(self.index_file, "r", encoding="utf-8") as handle:
                value = json.load(handle)
            return value if isinstance(value, dict) else {}
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning(f"Gemini cache index reset after read failure: {exc}")
            return {}

    @staticmethod
    def _result_storage_key(file_hash: str, cache_scope: str) -> str:
        """Filesystem-safe key for cached extraction JSON (scope avoids cross-mode hits)."""
        return f"{CACHE_VERSION}_{cache_scope}_{file_hash}"

    def get(self, file_hash: str, cache_scope: str = "auto") -> dict | None:
        key = self._result_storage_key(file_hash, cache_scope)
        try:
            cache_path = os.path.join(self.cache_dir, f"{key}.json")
            if os.path.exists(cache_path):
                with open(cache_path, "r", encoding="utf-8") as f:
                    logger.info(f"CACHE HIT: {key}")
                    return json.load(f)
        except Exception as e:
            logger.error(f"Cache Read Error: {e}")
        return None

    def save(self, file_hash: str, data: dict, cache_scope: str = "auto"):
        key = self._result_storage_key(file_hash, cache_scope)
        try:
            cache_path = os.path.join(self.cache_dir, f"{key}.json")
            self._atomic_write(cache_path, data)
            logger.debug(f"CACHE SAVED: {key}")
        except Exception as e:
            logger.error(f"Cache Write Error: {e}")
