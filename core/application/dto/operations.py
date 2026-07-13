"""Detached job and artifact descriptors shared by future adapters."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Mapping
from uuid import UUID


class JobStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLING = "cancelling"
    CANCELLED = "cancelled"
    AMBIGUOUS = "ambiguous"

    @property
    def is_terminal(self) -> bool:
        return self in {
            JobStatus.SUCCEEDED,
            JobStatus.FAILED,
            JobStatus.CANCELLED,
            JobStatus.AMBIGUOUS,
        }


class ArtifactStatus(str, Enum):
    QUARANTINED = "quarantined"
    READY = "ready"
    REJECTED = "rejected"
    EXPIRED = "expired"
    DELETED = "deleted"


class ArtifactPurpose(str, Enum):
    INLINE = "inline"
    DOWNLOAD = "download"
    PROCESSING = "processing"
    DELIVERY = "delivery"


@dataclass(frozen=True)
class JobSnapshot:
    job_id: UUID
    job_type: str
    status: JobStatus
    created_at: datetime
    updated_at: datetime
    progress_current: int = 0
    progress_total: int | None = None
    attempt_count: int = 0
    cancellation_requested: bool = False
    result_summary: Mapping[str, object] = field(default_factory=dict)
    error_code: str | None = None

    def __post_init__(self) -> None:
        if self.progress_current < 0:
            raise ValueError("progress_current cannot be negative")
        if self.progress_total is not None and self.progress_total < 0:
            raise ValueError("progress_total cannot be negative")
        if self.progress_total is not None and self.progress_current > self.progress_total:
            raise ValueError("progress_current cannot exceed progress_total")
        if self.attempt_count < 0:
            raise ValueError("attempt_count cannot be negative")

    @property
    def progress_percent(self) -> int | None:
        if not self.progress_total:
            return None
        return min(100, round((self.progress_current / self.progress_total) * 100))


@dataclass(frozen=True)
class ArtifactDescriptor:
    artifact_id: UUID
    kind: str
    status: ArtifactStatus
    content_type: str
    filename: str
    byte_count: int
    sha256: str
    created_at: datetime
    expires_at: datetime | None = None
    policy_id: int | None = None
    job_id: UUID | None = None

    def __post_init__(self) -> None:
        if self.byte_count < 0:
            raise ValueError("byte_count cannot be negative")
        if not self.filename.strip():
            raise ValueError("filename cannot be blank")
        if not self.content_type.strip():
            raise ValueError("content_type cannot be blank")
        if len(self.sha256) != 64 or any(ch not in "0123456789abcdef" for ch in self.sha256.lower()):
            raise ValueError("sha256 must be a 64-character hexadecimal digest")

    def is_expired(self, now: datetime) -> bool:
        return self.expires_at is not None and self.expires_at <= now
