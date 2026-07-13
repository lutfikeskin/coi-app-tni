"""Detached data contracts for presentation and worker adapters."""

from core.application.dto.common import PageResult
from core.application.dto.operations import (
    ArtifactDescriptor,
    ArtifactPurpose,
    ArtifactStatus,
    JobSnapshot,
    JobStatus,
)

__all__ = [
    "ArtifactDescriptor",
    "ArtifactPurpose",
    "ArtifactStatus",
    "JobSnapshot",
    "JobStatus",
    "PageResult",
]
