"""Filesystem-backed artifact store for durable local development."""

from __future__ import annotations

import json
import os
import re
from hashlib import sha256
from pathlib import Path
from threading import RLock

from core.application.artifact_storage import (
    ArtifactAlreadyExistsError,
    ArtifactNotFoundError,
    ArtifactStoreUnavailableError,
    StoredArtifact,
)

_SAFE_SEGMENT = re.compile(r"^[A-Za-z0-9._-]{1,200}$")


class FileSystemArtifactStore:
    """Atomic, overwrite-safe artifact store rooted at a private directory.

    Keys may be flat identifiers or slash-separated relative paths. Puts write
    through a temporary sibling file and rename into place so readers never
    observe a partial body. Metadata (content type and checksum) is stored
    beside the payload.
    """

    backend_name = "filesystem"

    def __init__(self, base_dir: str | Path) -> None:
        self._base_dir = Path(base_dir).resolve()
        self._lock = RLock()
        try:
            self._base_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ArtifactStoreUnavailableError(
                f"Artifact directory is unavailable: {self._base_dir}"
            ) from exc

    def put(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str | None = None,
    ) -> StoredArtifact:
        safe_key = self._validate_key(key)
        artifact_data = bytes(data)
        checksum = sha256(artifact_data).hexdigest()
        metadata = StoredArtifact(
            key=safe_key,
            size_bytes=len(artifact_data),
            content_type=content_type,
            checksum_sha256=checksum,
        )
        payload_path = self._payload_path(safe_key)
        meta_path = self._meta_path(safe_key)
        temp_payload = payload_path.with_name(payload_path.name + ".tmp")
        temp_meta = meta_path.with_name(meta_path.name + ".tmp")
        with self._lock:
            if payload_path.exists() or meta_path.exists():
                raise ArtifactAlreadyExistsError(f"Artifact already exists: {safe_key}")
            try:
                payload_path.parent.mkdir(parents=True, exist_ok=True)
                temp_payload.write_bytes(artifact_data)
                temp_meta.write_text(
                    json.dumps(
                        {
                            "key": metadata.key,
                            "size_bytes": metadata.size_bytes,
                            "content_type": metadata.content_type,
                            "checksum_sha256": metadata.checksum_sha256,
                        },
                        separators=(",", ":"),
                        sort_keys=True,
                    ),
                    encoding="utf-8",
                )
                os.replace(temp_payload, payload_path)
                os.replace(temp_meta, meta_path)
            except ArtifactAlreadyExistsError:
                raise
            except OSError as exc:
                self._cleanup_temps(temp_payload, temp_meta)
                raise ArtifactStoreUnavailableError(
                    f"Failed to store artifact: {safe_key}"
                ) from exc
            except Exception:
                self._cleanup_temps(temp_payload, temp_meta)
                raise
            return metadata

    def get(self, key: str) -> bytes:
        safe_key = self._validate_key(key)
        payload_path = self._payload_path(safe_key)
        with self._lock:
            try:
                return payload_path.read_bytes()
            except FileNotFoundError as exc:
                raise ArtifactNotFoundError(f"Artifact not found: {safe_key}") from exc
            except OSError as exc:
                raise ArtifactStoreUnavailableError(
                    f"Failed to read artifact: {safe_key}"
                ) from exc

    def delete(self, key: str) -> None:
        safe_key = self._validate_key(key)
        payload_path = self._payload_path(safe_key)
        meta_path = self._meta_path(safe_key)
        with self._lock:
            if not payload_path.exists() and not meta_path.exists():
                raise ArtifactNotFoundError(f"Artifact not found: {safe_key}")
            try:
                if payload_path.exists():
                    payload_path.unlink()
                if meta_path.exists():
                    meta_path.unlink()
            except OSError as exc:
                raise ArtifactStoreUnavailableError(
                    f"Failed to delete artifact: {safe_key}"
                ) from exc

    def stat(self, key: str) -> StoredArtifact:
        safe_key = self._validate_key(key)
        payload_path = self._payload_path(safe_key)
        meta_path = self._meta_path(safe_key)
        with self._lock:
            if not payload_path.exists():
                raise ArtifactNotFoundError(f"Artifact not found: {safe_key}")
            try:
                if meta_path.exists():
                    payload = json.loads(meta_path.read_text(encoding="utf-8"))
                    return StoredArtifact(
                        key=str(payload["key"]),
                        size_bytes=int(payload["size_bytes"]),
                        content_type=payload.get("content_type"),
                        checksum_sha256=str(payload["checksum_sha256"]),
                    )
                data = payload_path.read_bytes()
                return StoredArtifact(
                    key=safe_key,
                    size_bytes=len(data),
                    content_type=None,
                    checksum_sha256=sha256(data).hexdigest(),
                )
            except ArtifactNotFoundError:
                raise
            except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
                raise ArtifactStoreUnavailableError(
                    f"Failed to inspect artifact: {safe_key}"
                ) from exc

    def _validate_key(self, key: str) -> str:
        if not isinstance(key, str) or not key or key.startswith("/") or "\\" in key:
            raise ValueError("Artifact key must be a relative path of safe segments.")
        segments = key.split("/")
        if any(
            segment in {".", ".."} or not _SAFE_SEGMENT.fullmatch(segment)
            for segment in segments
        ):
            raise ValueError("Artifact key must be a relative path of safe segments.")
        return "/".join(segments)

    def _payload_path(self, key: str) -> Path:
        path = (self._base_dir / key).resolve()
        if path != self._base_dir and self._base_dir not in path.parents:
            raise ValueError("Artifact key escapes the configured store directory.")
        return path

    def _meta_path(self, key: str) -> Path:
        payload_path = self._payload_path(key)
        return payload_path.with_name(payload_path.name + ".meta.json")

    @staticmethod
    def _cleanup_temps(*paths: Path) -> None:
        for path in paths:
            try:
                if path.exists():
                    path.unlink()
            except OSError:
                pass
