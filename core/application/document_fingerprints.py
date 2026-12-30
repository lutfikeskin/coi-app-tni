"""Fingerprints that prove whether a returned document is one we produced.

Each final PDF gets an invisible document id in its metadata and, when it is
generated, a DocumentFingerprintRecord with its exact SHA-256, the id and its
normalized page text. Recording at generation (not delivery) keeps copies saved
from a preview viewer verifiable. A copy sent back later is genuine only when
its hash matches; otherwise its text is compared with the recorded text. The
hidden id only helps find the record and is never treated as proof.
"""

from __future__ import annotations

import hashlib
import io
import logging
from dataclasses import asdict, dataclass
from uuid import uuid4

import pypdf
from sqlalchemy.orm import Session

from core.application.coi_snapshots import PrintedPolicy
from core.application.identity_service import DEFAULT_TENANT_ID
from core.audit import AuditActor
from core.database import DocumentFingerprintPolicy, DocumentFingerprintRecord, Policy
from policyextract._util.policy_number import normalize_policy_number_for_matching

logger = logging.getLogger(__name__)

DOCUMENT_ID_METADATA_KEY = "/TNIDocumentID"
MAX_TEXT_PAGES = 10
MAX_TEXT_CHARS = 20_000


@dataclass(frozen=True)
class DocumentFingerprint:
    sha256: str
    document_uid: str | None
    text: str | None
    page_count: int | None = None


def pdf_sha256(pdf: bytes) -> str:
    return hashlib.sha256(pdf).hexdigest()


def stamp_document_id(pdf: bytes) -> bytes:
    """Return the PDF with a new hidden document id, or unchanged if it cannot be parsed."""
    try:
        writer = pypdf.PdfWriter(clone_from=io.BytesIO(pdf))
        writer.add_metadata({DOCUMENT_ID_METADATA_KEY: str(uuid4())})
        buffer = io.BytesIO()
        writer.write(buffer)
        return buffer.getvalue()
    except Exception as exc:  # delivery must never fail on the hidden id
        logger.warning("Document id could not be stamped: %s", type(exc).__name__)
        return pdf


def _reader(pdf: bytes) -> pypdf.PdfReader | None:
    try:
        return pypdf.PdfReader(io.BytesIO(pdf))
    except Exception:  # an unreadable copy has no id and no text
        return None


def _document_id(reader: pypdf.PdfReader) -> str | None:
    try:
        metadata = reader.metadata or {}
        value = str(metadata.get(DOCUMENT_ID_METADATA_KEY) or "").strip()
    except Exception:  # an unreadable copy simply has no id
        return None
    return value[:64] or None


def _normalized_text(reader: pypdf.PdfReader) -> str | None:
    # Page by page, so a long document stops being read once the kept text is
    # full; the result is the same as normalizing every page and truncating.
    lines: list[str] = []
    length = 0
    try:
        for page in reader.pages[:MAX_TEXT_PAGES]:
            for line in (page.extract_text() or "").splitlines():
                line = " ".join(line.split())
                if line:
                    lines.append(line)
                    length += len(line) + 1
            if length > MAX_TEXT_CHARS:
                break
    except Exception:  # scans and damaged files have no comparable text
        return None
    text = "\n".join(lines)[:MAX_TEXT_CHARS]
    return text or None


def read_document_id(pdf: bytes) -> str | None:
    reader = _reader(pdf)
    return _document_id(reader) if reader is not None else None


def normalized_text(pdf: bytes) -> str | None:
    """Return the page text as trimmed, single-spaced, non-empty lines."""
    reader = _reader(pdf)
    return _normalized_text(reader) if reader is not None else None


def fingerprint_pdf(pdf: bytes) -> DocumentFingerprint:
    """Hash, hidden id and text of a PDF, parsing it once."""
    reader = _reader(pdf)
    if reader is None:
        return DocumentFingerprint(sha256=pdf_sha256(pdf), document_uid=None, text=None)
    try:
        pages = len(reader.pages)
    except Exception:  # a broken page tree has no comparable text either
        pages = None
    return DocumentFingerprint(
        sha256=pdf_sha256(pdf),
        document_uid=_document_id(reader),
        text=_normalized_text(reader) if pages else None,
        page_count=pages,
    )


def record_fingerprint(
    session: Session,
    pdf: bytes,
    *,
    document_kind: str,
    policy: Policy,
    holder_name: str = "",
    actor: AuditActor | None = None,
    tenant_id: int = DEFAULT_TENANT_ID,
    policies: tuple[PrintedPolicy, ...] = (),
) -> DocumentFingerprintRecord:
    """Record one generated PDF so any copy of it can be verified later."""
    fingerprint = fingerprint_pdf(pdf)
    row = DocumentFingerprintRecord(
        tenant_id=tenant_id,
        coi_policies=[
            DocumentFingerprintPolicy(tenant_id=tenant_id, **asdict(line)) for line in policies
        ],
        document_kind=document_kind,
        policy_id=policy.id,
        policy_number=str(policy.policy_number or "").strip() or None,
        # Keep the legacy index for letters and pre-slot documents. A COI anchor
        # need not itself have a row printed on the certificate.
        policy_number_key=normalize_policy_number_for_matching(policy.policy_number)
        if not policies or any(line.policy_id == policy.id for line in policies)
        else None,
        holder_name=str(holder_name or "").strip() or None,
        content_sha256=fingerprint.sha256,
        document_uid=fingerprint.document_uid,
        content_text=fingerprint.text,
        actor_user_id=actor.user_id if actor is not None else None,
        actor_email=actor.email if actor is not None else None,
    )
    session.add(row)
    return row
