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
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from core.application.artifact_storage import ArtifactStorageError, ArtifactStore
from core.application.document_fingerprints import fingerprint_pdf, pdf_sha256
from core.application.dto.operations import ArtifactPurpose, ArtifactStatus, JobStatus
from core.application.errors import ResourceNotFoundError, UnsupportedMediaError
from core.application.job_operations import JobOperationsService
from core.audit import AuditActor
from core.database import Artifact, DocumentFingerprintRecord, DocumentIssuance, Job
from utils.policy_number_utils import normalize_policy_number_for_matching

VerificationStatus = Literal["genuine", "modified", "not_found", "no_text"]
MatchedBy = Literal["hash", "document_id", "policy_number", ""]

# A candidate must share most of its text to count as the source.
MIN_TEXT_SIMILARITY = 0.5
_CANDIDATE_BATCH = 500
_KEY_LOOKUP_CHUNK = 500
# Work bounds for an uploaded file. Issued documents are a page or two, and one
# policy has far fewer documents than the candidate cap, so neither bound can
# hide a real match; they stop a crafted file from costing unbounded work.
MAX_VERIFY_PAGES = 10
MAX_TEXT_CANDIDATES = 5_000
# The checked file is kept briefly so the browser's own PDF viewer can show it,
# like the Create COI preview; expired copies are deleted by artifact cleanup.
PREVIEW_JOB_TYPE = "document.verify_preview"
PREVIEW_TTL = timedelta(minutes=10)
_PREVIEW_SLOT = "preview"
_WORD = re.compile(r"\S+")
# A policy number may be printed across several words ("CA 7713042 05").
_MAX_NUMBER_WORDS = 5
_MIN_KEY_LENGTH = 4
_MAX_KEY_LENGTH = 40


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
        exact = self._exact(pdf_sha256(pdf))
        if exact is not None:
            return VerificationResult(
                status="genuine",
                matched_by="hash",
                issued=self._issued(exact),
                similarity=1.0,
            )

        fingerprint = fingerprint_pdf(pdf)
        if fingerprint.page_count is not None and fingerprint.page_count > MAX_VERIFY_PAGES:
            raise UnsupportedMediaError(
                f"This PDF has {fingerprint.page_count} pages. Only PDFs of up to "
                f"{MAX_VERIFY_PAGES} pages can be checked."
            )
        text = fingerprint.text
        if not text:
            # Without text nothing can corroborate a match, not even a hidden id.
            return VerificationResult(status="no_text")
        received = text.split("\n")
        # Metadata is writable, so the hidden id only picks candidates; the text
        # must still be close enough before a copy counts as one of ours.
        document_uid = fingerprint.document_uid
        if document_uid:
            candidates = self._candidate_texts(
                DocumentFingerprintRecord.document_uid == document_uid
            )
            result = self._compare(candidates, received, matched_by="document_id")
            if result.similarity >= MIN_TEXT_SIMILARITY:
                return result
        condition = self._policy_number_condition(text)
        if condition is None:
            return VerificationResult(status="not_found")
        result = self._compare(
            self._candidate_texts(condition), received, matched_by="policy_number"
        )
        if result.similarity < MIN_TEXT_SIMILARITY:
            return VerificationResult(status="not_found")
        return result

    def _compare(
        self, candidates: Iterable[tuple[int, str]], received: list[str], *, matched_by: MatchedBy
    ) -> VerificationResult:
        """Pick the closest candidate text. Every candidate is considered; the
        cheap upper bounds skip those that cannot beat the best so far."""
        matcher = difflib.SequenceMatcher(None, autojunk=False)
        matcher.set_seq2(received)
        best: tuple[float, int, list[str]] | None = None
        for fingerprint_id, content_text in candidates:
            issued = content_text.split("\n") if content_text else []
            matcher.set_seq1(issued)
            floor = best[0] if best is not None else -1.0
            if matcher.real_quick_ratio() <= floor or matcher.quick_ratio() <= floor:
                continue
            ratio = matcher.ratio()
            if ratio > floor:
                best = (ratio, fingerprint_id, issued)
        if best is None:
            return VerificationResult(status="not_found")
        ratio, fingerprint_id, issued = best
        row = self.session.get(DocumentFingerprintRecord, fingerprint_id)
        return VerificationResult(
            status="modified",
            matched_by=matched_by,
            issued=self._issued(row),
            changes=_changes(issued, received),
            similarity=ratio,
            issued_text=row.content_text or "",
        )

    def _exact(self, sha256: str) -> DocumentFingerprintRecord | None:
        return self.session.scalars(
            select(DocumentFingerprintRecord)
            .where(
                DocumentFingerprintRecord.tenant_id == self.tenant_id,
                DocumentFingerprintRecord.content_sha256 == sha256,
            )
            .order_by(DocumentFingerprintRecord.created_at, DocumentFingerprintRecord.id)
            .limit(1)
        ).first()

    def _candidate_texts(self, condition) -> Iterator[tuple[int, str]]:
        # Stream id and text only (newest first). The cap is far above the
        # documents of the few policies a real copy names, so an older
        # document stays matchable however many were generated since.
        rows = self.session.execute(
            select(DocumentFingerprintRecord.id, DocumentFingerprintRecord.content_text)
            .where(
                DocumentFingerprintRecord.tenant_id == self.tenant_id,
                DocumentFingerprintRecord.content_text.is_not(None),
                condition,
            )
            .order_by(
                DocumentFingerprintRecord.created_at.desc(), DocumentFingerprintRecord.id.desc()
            )
            .limit(MAX_TEXT_CANDIDATES)
            .execution_options(yield_per=_CANDIDATE_BATCH)
        )
        for fingerprint_id, content_text in rows:
            yield int(fingerprint_id), str(content_text)

    def _policy_number_condition(self, text: str):
        # Matches the snapshot's matching key, so a deleted policy still matches.
        keys = policy_number_keys(text)
        if not keys:
            return None
        # Every run of words is a possible key; only those that are a recorded
        # policy number go into the candidate query. Looking them up in chunks
        # of the document's own keys bounds the work by the document (its text
        # is capped), not by how many policies the tenant has ever had.
        ordered = sorted(keys)
        known: set[str] = set()
        for start in range(0, len(ordered), _KEY_LOOKUP_CHUNK):
            known.update(
                self.session.scalars(
                    select(DocumentFingerprintRecord.policy_number_key)
                    .where(
                        DocumentFingerprintRecord.tenant_id == self.tenant_id,
                        DocumentFingerprintRecord.policy_number_key.in_(
                            ordered[start : start + _KEY_LOOKUP_CHUNK]
                        ),
                    )
                    .distinct()
                )
            )
        matched = sorted(known)
        return DocumentFingerprintRecord.policy_number_key.in_(matched) if matched else None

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


def policy_number_keys(text: str) -> set[str]:
    """Matching keys of every run of up to five words on each line of the text.

    Keys use the policy-number matching rule (letters and digits only), so a
    number matches however it is spaced, dashed or cased on the document.
    """
    keys: set[str] = set()
    for line in text.splitlines():
        words = _WORD.findall(line)
        for start in range(len(words)):
            for end in range(start + 1, min(start + _MAX_NUMBER_WORDS, len(words)) + 1):
                key = normalize_policy_number_for_matching(" ".join(words[start:end]))
                if key and _MIN_KEY_LENGTH <= len(key) <= _MAX_KEY_LENGTH:
                    keys.add(key)
    return keys


def _changes(issued: list[str], received: list[str]) -> tuple[TextChange, ...]:
    matcher = difflib.SequenceMatcher(None, issued, received, autojunk=False)
    return tuple(
        TextChange(issued=tuple(issued[i1:i2]), received=tuple(received[j1:j2]))
        for tag, i1, i2, j1, j2 in matcher.get_opcodes()
        if tag != "equal"
    )
