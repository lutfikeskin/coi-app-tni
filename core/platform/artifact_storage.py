"""Shared artifact-store construction for HTTP and background processes."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

from core.application.artifact_storage import ArtifactStore, InMemoryArtifactStore
from core.application.artifact_storage_fs import FileSystemArtifactStore
from core.application.artifact_storage_s3 import S3ArtifactStore
from core.platform.production import application_environment


@dataclass(frozen=True)
class ArtifactStorageSettings:
    environment: str = "development"
    artifact_dir: str = ""
    s3_bucket: str = ""
    s3_endpoint_url: str = ""
    s3_access_key: str = ""
    s3_secret_key: str = ""
    s3_region: str = "us-east-1"
    s3_prefix: str = "artifacts"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "ArtifactStorageSettings":
        source = os.environ if env is None else env
        return cls(
            environment=application_environment(source),
            **{
                name: (source.get("WEB_" + name.upper()) or "").strip() or default
                for name, default in (
                    ("artifact_dir", ""), ("s3_bucket", ""), ("s3_endpoint_url", ""),
                    ("s3_access_key", ""), ("s3_secret_key", ""),
                    ("s3_region", "us-east-1"), ("s3_prefix", "artifacts"),
                )
            },
        )


def build_artifact_store(settings: ArtifactStorageSettings) -> ArtifactStore:
    if settings.environment == "production" and not settings.s3_bucket:
        raise ValueError("WEB_S3_BUCKET is required in production; local artifact storage is not durable.")
    if settings.s3_bucket:
        import boto3

        return S3ArtifactStore(
            bucket=settings.s3_bucket,
            client=boto3.client(
                "s3",
                endpoint_url=settings.s3_endpoint_url or None,
                aws_access_key_id=settings.s3_access_key or None,
                aws_secret_access_key=settings.s3_secret_key or None,
                region_name=settings.s3_region,
            ),
            prefix=settings.s3_prefix,
        )
    if settings.artifact_dir:
        return FileSystemArtifactStore(settings.artifact_dir)
    return InMemoryArtifactStore()
