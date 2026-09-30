"""Detached job and artifact descriptors shared by future adapters."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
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
    safe_error_message: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None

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
    purpose: ArtifactPurpose = ArtifactPurpose.DOWNLOAD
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
        if len(self.sha256) != 64 or any(
            ch not in "0123456789abcdef" for ch in self.sha256.lower()
        ):
            raise ValueError("sha256 must be a 64-character hexadecimal digest")

    def is_expired(self, now: datetime) -> bool:
        return self.expires_at is not None and self.expires_at <= now


@dataclass(frozen=True)
class OutboxEnvelope:
    version: int
    job_id: UUID

    def __post_init__(self) -> None:
        if self.version != 1:
            raise ValueError("Unsupported outbox envelope version")

    def as_dict(self) -> dict[str, object]:
        return {"version": self.version, "job_id": str(self.job_id)}


@dataclass(frozen=True)
class JobClaim:
    job_id: UUID
    lease_token: UUID
    lease_owner: str
    lease_expires_at: datetime
    attempt_count: int

    def __post_init__(self) -> None:
        if not self.lease_owner.strip():
            raise ValueError("lease_owner cannot be blank")
        if self.attempt_count < 1:
            raise ValueError("attempt_count must be positive")


@dataclass(frozen=True)
class CreatedJob:
    snapshot: JobSnapshot
    created: bool


@dataclass(frozen=True)
class ReportJobDetail:
    snapshot: JobSnapshot
    artifact: ArtifactDescriptor | None = None


@dataclass(frozen=True)
class RecentReportJob:
    detail: ReportJobDetail
    report_format: str


@dataclass(frozen=True)
class ExtractionJobDetail:
    snapshot: JobSnapshot
    source_artifact: ArtifactDescriptor | None = None
    result_artifact: ArtifactDescriptor | None = None
    extraction_run_id: int | None = None
    display_filename: str = ""
    has_review_payload: bool = False
    can_retry: bool = False
    retry_unavailable_reason: str = ""
    ocr_approval_available: bool = False
    ocr_approved_job_uuid: str = ""
    ocr_approved_from: str = ""
    purpose: str = ""
    corpus: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class MaintenanceCounters:
    """Bounded operational counters from reconcile/cleanup sweeps."""

    outbox_published: int = 0
    outbox_publish_skipped: int = 0
    outbox_reset_for_republish: int = 0
    jobs_requeued: int = 0
    jobs_failed_exhausted: int = 0
    artifacts_expired: int = 0
    artifacts_deleted: int = 0
    artifact_errors: int = 0

    def merged(self, other: MaintenanceCounters) -> MaintenanceCounters:
        return MaintenanceCounters(
            outbox_published=self.outbox_published + other.outbox_published,
            outbox_publish_skipped=self.outbox_publish_skipped + other.outbox_publish_skipped,
            outbox_reset_for_republish=self.outbox_reset_for_republish
            + other.outbox_reset_for_republish,
            jobs_requeued=self.jobs_requeued + other.jobs_requeued,
            jobs_failed_exhausted=self.jobs_failed_exhausted + other.jobs_failed_exhausted,
            artifacts_expired=self.artifacts_expired + other.artifacts_expired,
            artifacts_deleted=self.artifacts_deleted + other.artifacts_deleted,
            artifact_errors=self.artifact_errors + other.artifact_errors,
        )
