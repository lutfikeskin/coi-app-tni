"""Framework-neutral artifact storage port and in-memory adapter."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from hashlib import sha256
from threading import RLock
from typing import Protocol


@dataclass(frozen=True)
class StoredArtifact:
    """Immutable metadata for one stored artifact."""

    key: str
    size_bytes: int
    content_type: str | None
    checksum_sha256: str


class ArtifactStorageError(Exception):
    """Base error for stable artifact storage failures."""


class ArtifactNotFoundError(ArtifactStorageError):
    """Raised when an artifact key does not exist."""


class ArtifactAlreadyExistsError(ArtifactStorageError):
    """Raised when a put would overwrite an existing artifact."""


class ArtifactStoreUnavailableError(ArtifactStorageError):
    """Raised when the backing store cannot complete an operation."""


class ArtifactStore(Protocol):
    """Storage port for report artifacts addressed by caller-supplied keys."""

    def put(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str | None = None,
    ) -> StoredArtifact: ...

    def get(self, key: str) -> bytes: ...

    def delete(self, key: str) -> None: ...

    def stat(self, key: str) -> StoredArtifact: ...


class InMemoryArtifactStore:
    """Thread-safe artifact store for development and tests.

    ``failure_plan`` maps operation names (``put``, ``get``, ``delete``, or
    ``stat``) to the number of upcoming calls that should fail. Failures may
    also be scheduled later with :meth:`inject_failure`.
    """

    backend_name = "memory"
    _OPERATIONS = frozenset({"put", "get", "delete", "stat"})

    def __init__(
        self,
        *,
        failure_plan: Mapping[str, int] | None = None,
        fail_operations: Iterable[str] = (),
    ) -> None:
        self._lock = RLock()
        self._artifacts: dict[str, tuple[bytes, StoredArtifact]] = {}
        self._pending_failures: dict[str, int] = defaultdict(int)
        for operation in fail_operations:
            self.inject_failure(operation)
        for operation, count in (failure_plan or {}).items():
            self.inject_failure(operation, count=count)

    def inject_failure(self, operation: str, *, count: int = 1) -> None:
        """Schedule deterministic unavailable errors for an operation."""

        if operation not in self._OPERATIONS:
            raise ValueError(f"Unsupported artifact store operation: {operation}")
        if count < 0:
            raise ValueError("Failure count cannot be negative.")
        with self._lock:
            self._pending_failures[operation] += count

    def put(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str | None = None,
    ) -> StoredArtifact:
        artifact_data = bytes(data)
        with self._lock:
            self._raise_injected_failure("put")
            if key in self._artifacts:
                raise ArtifactAlreadyExistsError(f"Artifact already exists: {key}")
            metadata = StoredArtifact(
                key=key,
                size_bytes=len(artifact_data),
                content_type=content_type,
                checksum_sha256=sha256(artifact_data).hexdigest(),
            )
            self._artifacts[key] = (artifact_data, metadata)
            return metadata

    def get(self, key: str) -> bytes:
        with self._lock:
            self._raise_injected_failure("get")
            try:
                data = self._artifacts[key][0]
            except KeyError as exc:
                raise ArtifactNotFoundError(f"Artifact not found: {key}") from exc
            return memoryview(data).tobytes()

    def delete(self, key: str) -> None:
        with self._lock:
            self._raise_injected_failure("delete")
            try:
                del self._artifacts[key]
            except KeyError as exc:
                raise ArtifactNotFoundError(f"Artifact not found: {key}") from exc

    def stat(self, key: str) -> StoredArtifact:
        with self._lock:
            self._raise_injected_failure("stat")
            try:
                return self._artifacts[key][1]
            except KeyError as exc:
                raise ArtifactNotFoundError(f"Artifact not found: {key}") from exc

    def _raise_injected_failure(self, operation: str) -> None:
        remaining = self._pending_failures[operation]
        if remaining <= 0:
            return
        self._pending_failures[operation] = remaining - 1
        raise ArtifactStoreUnavailableError(
            f"Injected artifact store failure during {operation}."
        )
