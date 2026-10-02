"""Check whether a returned PDF is a document this agency produced, unchanged.

Only the SHA-256 of the exact bytes proves a copy is genuine. When it does not
match, the hidden document id (or a policy number in the text) finds the
generated document it was most likely made from, and the recorded text is
compared line by line with the copy's text so staff can show what changed.
Fingerprints are recorded at generation; deliveries are the issuances that
share the document's hash.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from core.application.artifact_storage import ArtifactStorageError, ArtifactStore
from core.application.document_fingerprints import normalized_text, pdf_sha256, read_document_id
from core.application.dto.operations import ArtifactPurpose, ArtifactStatus, JobStatus
from core.application.errors import ResourceNotFoundError
from core.application.job_operations import JobOperationsService
from core.audit import AuditActor
from core.database import Artifact, DocumentFingerprintRecord, DocumentIssuance, Job

VerificationStatus = Literal["genuine", "modified", "not_found", "no_text"]
MatchedBy = Literal["hash", "document_id", "policy_number", ""]

# A candidate must share most of its text to count as the source.
MIN_TEXT_SIMILARITY = 0.5
MAX_CANDIDATES = 200
# The checked file is kept briefly so the browser's own PDF viewer can show it,
# like the Create COI preview; expired copies are deleted by artifact cleanup.
PREVIEW_JOB_TYPE = "document.verify_preview"
PREVIEW_TTL = timedelta(minutes=10)
_PREVIEW_SLOT = "preview"
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9\-/.]{3,39}")


@dataclass(frozen=True)
class IssuedDocument:
    """A document we generated, with what is known about its delivery."""

    fingerprint_id: int
    document_kind: str
    prepared_at: datetime
    prepared_by: str
    holder_name: str
    policy_id: int | None
    policy_number: str
    insured_name: str
    delivery_count: int = 0
    last_delivered_at: datetime | None = None
    delivery_channels: tuple[str, ...] = ()


@dataclass(frozen=True)
class TextChange:
    issued: tuple[str, ...]
    received: tuple[str, ...]


@dataclass(frozen=True)
class VerificationResult:
    status: VerificationStatus
    matched_by: MatchedBy = ""
    issued: IssuedDocument | None = None
    changes: tuple[TextChange, ...] = ()
    similarity: float = 0.0
    issued_text: str = ""


class DocumentVerificationService:
    def __init__(
        self,
        session: Session,
        *,
        tenant_id: int,
        artifact_store: ArtifactStore | None = None,
        actor: AuditActor | None = None,
    ):
        self.session = session
        self.tenant_id = int(tenant_id)
        self.artifact_store = artifact_store
        self.actor = actor

    def store_preview(self, pdf: bytes, filename: str) -> str | None:
        """Keep the checked file for PREVIEW_TTL; return its preview id, or None."""
        if self.artifact_store is None:
            return None
        operations = JobOperationsService(self.session, actor=self.actor)
        now = datetime.utcnow()
        job = Job(
            job_uuid=str(uuid4()),
            job_type=PREVIEW_JOB_TYPE,
            status=JobStatus.SUCCEEDED.value,
            request_json={},
            request_fingerprint="preview",
            actor_user_id=self.actor.user_id if self.actor else None,
            available_at=now,
            created_at=now,
            updated_at=now,
            started_at=now,
            finished_at=now,
            result_summary_json={},
        )
        self.session.add(job)
        self.session.flush()
        storage_key = f"jobs/{job.job_uuid}/preview/{uuid4()}.pdf"
        try:
            stored = self.artifact_store.put(storage_key, pdf, content_type="application/pdf")
        except ArtifactStorageError:
            return None
        operations.attach_ready_artifact(
            job,
            artifact_uuid=str(uuid4()),
            storage_backend=getattr(self.artifact_store, "backend_name", "memory"),
            storage_key=storage_key,
            filename=filename or "document.pdf",
            content_type="application/pdf",
            byte_count=stored.size_bytes,
            sha256=stored.checksum_sha256,
            expires_at=now + PREVIEW_TTL,
            kind="verify_preview_pdf",
            purpose=ArtifactPurpose.PROCESSING,
            result_slot=_PREVIEW_SLOT,
        )
        return str(job.job_uuid)

    def load_preview(self, preview_id: str) -> tuple[bytes, str]:
        """Return (content, filename) of the current user's unexpired preview."""
        not_found = ResourceNotFoundError("The preview has expired. Check the file again.")
        if self.artifact_store is None:
            raise not_found
        job = (
            self.session.query(Job)
            .filter(
                Job.job_uuid == str(preview_id),
                Job.job_type == PREVIEW_JOB_TYPE,
                Job.actor_user_id == (self.actor.user_id if self.actor else None),
            )
            .one_or_none()
        )
        artifact = (
            self.session.query(Artifact)
            .filter(Artifact.job_id == job.id, Artifact.result_slot == _PREVIEW_SLOT)
            .one_or_none()
            if job is not None
            else None
        )
        if (
            artifact is None
            or artifact.status != ArtifactStatus.READY.value
            or (artifact.expires_at is not None and artifact.expires_at <= datetime.utcnow())
        ):
            raise not_found
        try:
            content = self.artifact_store.get(str(artifact.storage_key))
        except ArtifactStorageError:
            raise not_found from None
        return content, str(artifact.filename)

    def verify(self, pdf: bytes) -> VerificationResult:
        exact = self._fingerprints(DocumentFingerprintRecord.content_sha256 == pdf_sha256(pdf))
        if exact:
            return VerificationResult(
                status="genuine",
                matched_by="hash",
                issued=self._issued(exact[0]),
                similarity=1.0,
            )

        text = normalized_text(pdf)
        if not text:
            # Without text nothing can corroborate a match, not even a hidden id.
            return VerificationResult(status="no_text")
        received = text.split("\n")
        # Metadata is writable, so the hidden id only picks candidates; the text
        # must still be close enough before a copy counts as one of ours.
        document_uid = read_document_id(pdf)
        if document_uid:
            candidates = self._fingerprints(DocumentFingerprintRecord.document_uid == document_uid)
            result = self._compare(candidates, received, matched_by="document_id")
            if result.similarity >= MIN_TEXT_SIMILARITY:
                return result
        candidates = self._fingerprints_for_policy_numbers(text)
        result = self._compare(candidates, received, matched_by="policy_number")
        if result.similarity < MIN_TEXT_SIMILARITY:
            return VerificationResult(status="not_found")
        return result

    def _compare(
        self,
        candidates: list[DocumentFingerprintRecord],
        received: list[str],
        *,
        matched_by: MatchedBy,
    ) -> VerificationResult:
        best: tuple[float, DocumentFingerprintRecord, list[str]] | None = None
        for row in candidates:
            issued = (row.content_text or "").split("\n") if row.content_text else []
            ratio = difflib.SequenceMatcher(None, issued, received, autojunk=False).ratio()
            if best is None or ratio > best[0]:
                best = (ratio, row, issued)
        if best is None:
            return VerificationResult(status="not_found")
        ratio, row, issued = best
        return VerificationResult(
            status="modified",
            matched_by=matched_by,
            issued=self._issued(row),
            changes=_changes(issued, received),
            similarity=ratio,
            issued_text=row.content_text or "",
        )

    def _fingerprints(self, condition) -> list[DocumentFingerprintRecord]:
        return list(
            self.session.scalars(
                select(DocumentFingerprintRecord)
                .where(DocumentFingerprintRecord.tenant_id == self.tenant_id, condition)
                .order_by(DocumentFingerprintRecord.created_at, DocumentFingerprintRecord.id)
                .limit(MAX_CANDIDATES)
            )
        )

    def _fingerprints_for_policy_numbers(self, text: str) -> list[DocumentFingerprintRecord]:
        # Matches the policy number snapshot, so a deleted policy still matches.
        tokens = {match.group(0) for match in _TOKEN.finditer(text)}
        if not tokens:
            return []
        return list(
            self.session.scalars(
                select(DocumentFingerprintRecord)
                .where(
                    DocumentFingerprintRecord.tenant_id == self.tenant_id,
                    DocumentFingerprintRecord.content_text.is_not(None),
                    DocumentFingerprintRecord.policy_number.in_(sorted(tokens)),
                )
                .order_by(
                    DocumentFingerprintRecord.created_at.desc(),
                    DocumentFingerprintRecord.id.desc(),
                )
                .limit(MAX_CANDIDATES)
            )
        )

    def _issued(self, row: DocumentFingerprintRecord) -> IssuedDocument:
        policy = row.policy
        deliveries = self.session.execute(
            select(
                func.count(DocumentIssuance.id),
                func.max(DocumentIssuance.issued_at),
            ).where(
                DocumentIssuance.tenant_id == self.tenant_id,
                DocumentIssuance.content_sha256 == row.content_sha256,
            )
        ).one()
        channels = self.session.scalars(
            select(DocumentIssuance.delivery_channel)
            .where(
                DocumentIssuance.tenant_id == self.tenant_id,
                DocumentIssuance.content_sha256 == row.content_sha256,
            )
            .distinct()
        ).all()
        return IssuedDocument(
            fingerprint_id=int(row.id),
            document_kind=str(row.document_kind),
            prepared_at=row.created_at,
            prepared_by=str(row.actor_email or ""),
            holder_name=str(row.holder_name or ""),
            policy_id=row.policy_id,
            policy_number=str(
                row.policy_number or (policy.policy_number if policy is not None else "") or ""
            ),
            insured_name=str(policy.insured_name or "") if policy is not None else "",
            delivery_count=int(deliveries[0] or 0),
            last_delivered_at=deliveries[1],
            delivery_channels=tuple(sorted(str(channel) for channel in channels)),
        )


def _changes(issued: list[str], received: list[str]) -> tuple[TextChange, ...]:
    matcher = difflib.SequenceMatcher(None, issued, received, autojunk=False)
    return tuple(
        TextChange(issued=tuple(issued[i1:i2]), received=tuple(received[j1:j2]))
        for tag, i1, i2, j1, j2 in matcher.get_opcodes()
        if tag != "equal"
    )
