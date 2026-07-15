"""S3-compatible artifact store for private object storage backends."""

from __future__ import annotations

import re
from hashlib import sha256
from typing import Any

from core.application.artifact_storage import (
    ArtifactAlreadyExistsError,
    ArtifactNotFoundError,
    ArtifactStoreUnavailableError,
    StoredArtifact,
)

_SAFE_SEGMENT = re.compile(r"^[A-Za-z0-9._-]{1,200}$")


class S3ArtifactStore:
    """Private S3-compatible artifact store using opaque caller-supplied keys.

    The store never returns bucket credentials or presigned URLs to callers.
    Overwrites are rejected. Integrity metadata is stored in object metadata and
    verified on read.
    """

    backend_name = "s3"

    def __init__(
        self,
        *,
        bucket: str,
        client: Any,
        prefix: str = "artifacts",
    ) -> None:
        if not bucket or not str(bucket).strip():
            raise ValueError("S3 artifact bucket is required.")
        self.bucket = str(bucket).strip()
        self.client = client
        self.prefix = str(prefix or "artifacts").strip().strip("/")

    def put(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str | None = None,
    ) -> StoredArtifact:
        object_key = self._object_key(key)
        artifact_data = bytes(data)
        checksum = sha256(artifact_data).hexdigest()
        metadata = StoredArtifact(
            key=self._validate_key(key),
            size_bytes=len(artifact_data),
            content_type=content_type,
            checksum_sha256=checksum,
        )
        try:
            self.client.head_object(Bucket=self.bucket, Key=object_key)
        except Exception as exc:
            if not self._is_not_found(exc):
                raise ArtifactStoreUnavailableError(
                    f"Failed to inspect artifact: {metadata.key}"
                ) from exc
        else:
            raise ArtifactAlreadyExistsError(f"Artifact already exists: {metadata.key}")
        extra_args: dict[str, object] = {
            "Metadata": {
                "checksum-sha256": checksum,
                "artifact-key": metadata.key,
            }
        }
        if content_type:
            extra_args["ContentType"] = content_type
        try:
            self.client.put_object(
                Bucket=self.bucket,
                Key=object_key,
                Body=artifact_data,
                **extra_args,
            )
        except Exception as exc:
            raise ArtifactStoreUnavailableError(
                f"Failed to store artifact: {metadata.key}"
            ) from exc
        return metadata

    def get(self, key: str) -> bytes:
        object_key = self._object_key(key)
        safe_key = self._validate_key(key)
        try:
            response = self.client.get_object(Bucket=self.bucket, Key=object_key)
            body = response["Body"].read()
            expected = (response.get("Metadata") or {}).get("checksum-sha256")
        except Exception as exc:
            if self._is_not_found(exc):
                raise ArtifactNotFoundError(f"Artifact not found: {safe_key}") from exc
            raise ArtifactStoreUnavailableError(
                f"Failed to read artifact: {safe_key}"
            ) from exc
        if expected and sha256(body).hexdigest() != expected:
            raise ArtifactStoreUnavailableError(
                f"Artifact checksum mismatch: {safe_key}"
            )
        return body

    def delete(self, key: str) -> None:
        object_key = self._object_key(key)
        safe_key = self._validate_key(key)
        try:
            self.client.head_object(Bucket=self.bucket, Key=object_key)
        except Exception as exc:
            if self._is_not_found(exc):
                raise ArtifactNotFoundError(f"Artifact not found: {safe_key}") from exc
            raise ArtifactStoreUnavailableError(
                f"Failed to inspect artifact: {safe_key}"
            ) from exc
        try:
            self.client.delete_object(Bucket=self.bucket, Key=object_key)
        except Exception as exc:
            raise ArtifactStoreUnavailableError(
                f"Failed to delete artifact: {safe_key}"
            ) from exc

    def stat(self, key: str) -> StoredArtifact:
        object_key = self._object_key(key)
        safe_key = self._validate_key(key)
        try:
            response = self.client.head_object(Bucket=self.bucket, Key=object_key)
        except Exception as exc:
            if self._is_not_found(exc):
                raise ArtifactNotFoundError(f"Artifact not found: {safe_key}") from exc
            raise ArtifactStoreUnavailableError(
                f"Failed to inspect artifact: {safe_key}"
            ) from exc
        metadata = response.get("Metadata") or {}
        checksum = metadata.get("checksum-sha256") or ""
        if not checksum:
            raise ArtifactStoreUnavailableError(
                f"Artifact is missing integrity metadata: {safe_key}"
            )
        return StoredArtifact(
            key=safe_key,
            size_bytes=int(response.get("ContentLength") or 0),
            content_type=response.get("ContentType"),
            checksum_sha256=checksum,
        )

    def _object_key(self, key: str) -> str:
        return f"{self.prefix}/{self._validate_key(key)}"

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

    @staticmethod
    def _is_not_found(exc: Exception) -> bool:
        response = getattr(exc, "response", None)
        if isinstance(response, dict):
            error = response.get("Error") or {}
            if error.get("Code") in {"404", "NoSuchKey", "NotFound"}:
                return True
            http_status = (response.get("ResponseMetadata") or {}).get("HTTPStatusCode")
            if http_status == 404:
                return True
        name = type(exc).__name__
        return name in {"NoSuchKey", "404", "NotFound", "ClientError"} and "404" in str(exc)
