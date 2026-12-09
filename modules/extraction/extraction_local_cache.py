"""Local JSON extraction cache: the app's settings around the library's file cache.

The file store is policyextract.hooks.FileResultCache, which takes its directory
and TTL only as arguments; DEFAULT_CACHE_TTL_HOURS is re-exported from there and
extraction_result_cache_scope from policyextract.pipeline.cache_keys for
compatibility.
Remove in Milestone 9 of the extraction library ExecPlan.

This module reads the environment, builds the cache key from CACHE_VERSION, the
selection scope and the document hash, and keeps the ExtractionCache interface the
pipeline and the cleanup task use.
"""

import os
import tempfile

from policyextract.hooks import DEFAULT_CACHE_TTL_HOURS, FileResultCache
from policyextract.pipeline.cache_keys import extraction_result_cache_scope

from .cache_version import CACHE_VERSION

__all__ = [
    "DEFAULT_CACHE_TTL_HOURS",
    "ExtractionCache",
    "cache_ttl_hours",
    "extraction_result_cache_scope",
]


def cache_ttl_hours() -> float:
    raw = (os.environ.get("EXTRACTION_CACHE_TTL_HOURS") or "").strip()
    try:
        value = float(raw) if raw else DEFAULT_CACHE_TTL_HOURS
    except ValueError:
        return DEFAULT_CACHE_TTL_HOURS
    return value if value > 0 else DEFAULT_CACHE_TTL_HOURS


class ExtractionCache:
    def __init__(self, cache_dir: str | None = None, *, ttl_hours: float | None = None):
        # Railway runs application code from a read-only image layer. Keep this
        # opportunistic cache in the writable temporary filesystem instead of
        # beside the deployed source. It is deliberately ephemeral: extraction
        # artifacts and review data remain in their durable stores.
        self.cache_dir = (
            cache_dir
            or os.environ.get("EXTRACTION_CACHE_DIR")
            or os.path.join(tempfile.gettempdir(), "coi-extraction-cache")
        )
        self._store = FileResultCache(
            self.cache_dir,
            ttl_hours=ttl_hours if ttl_hours is not None else cache_ttl_hours(),
        )
        self.index_file = self._store.index_file
        self.ttl_seconds = self._store.ttl_seconds

    def purge_expired(self) -> int:
        """Delete cached results and leftover temp files older than the TTL."""
        return self._store.purge_expired()

    @staticmethod
    def _result_storage_key(file_hash: str, cache_scope: str) -> str:
        """Filesystem-safe key for cached extraction JSON (scope avoids cross-mode hits)."""
        return f"{CACHE_VERSION}_{cache_scope}_{file_hash}"

    def get(self, file_hash: str, cache_scope: str = "auto") -> dict | None:
        return self._store.get(self._result_storage_key(file_hash, cache_scope))

    def save(self, file_hash: str, data: dict, cache_scope: str = "auto"):
        self._store.put(self._result_storage_key(file_hash, cache_scope), data)
