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
from dataclasses import dataclass
from uuid import uuid4

import pypdf
from sqlalchemy.orm import Session

from core.application.identity_service import DEFAULT_TENANT_ID
from core.audit import AuditActor
from core.database import DocumentFingerprintRecord, Policy
from utils.policy_number_utils import normalize_policy_number_for_matching

logger = logging.getLogger(__name__)

DOCUMENT_ID_METADATA_KEY = "/TNIDocumentID"
MAX_TEXT_PAGES = 10
MAX_TEXT_CHARS = 20_000


@dataclass(frozen=True)
class DocumentFingerprint:
    sha256: str
    document_uid: str | None
    text: str | None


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


def read_document_id(pdf: bytes) -> str | None:
    try:
        metadata = pypdf.PdfReader(io.BytesIO(pdf)).metadata or {}
        value = str(metadata.get(DOCUMENT_ID_METADATA_KEY) or "").strip()
    except Exception:  # an unreadable copy simply has no id
        return None
    return value[:64] or None


def normalized_text(pdf: bytes) -> str | None:
    """Return the page text as trimmed, single-spaced, non-empty lines."""
    try:
        reader = pypdf.PdfReader(io.BytesIO(pdf))
        raw = "\n".join(page.extract_text() or "" for page in reader.pages[:MAX_TEXT_PAGES])
    except Exception:  # scans and damaged files have no comparable text
        return None
    lines = [" ".join(line.split()) for line in raw.splitlines()]
    text = "\n".join(line for line in lines if line)[:MAX_TEXT_CHARS]
    return text or None


def fingerprint_pdf(pdf: bytes) -> DocumentFingerprint:
    return DocumentFingerprint(
        sha256=pdf_sha256(pdf),
        document_uid=read_document_id(pdf),
        text=normalized_text(pdf),
    )


def record_fingerprint(
    session: Session,
    pdf: bytes,
    *,
    document_kind: str,
    policy: Policy,
    holder_name: str = "",
    actor: AuditActor | None = None,
) -> DocumentFingerprintRecord:
    """Record one generated PDF so any copy of it can be verified later."""
    fingerprint = fingerprint_pdf(pdf)
    row = DocumentFingerprintRecord(
        tenant_id=DEFAULT_TENANT_ID,
        document_kind=document_kind,
        policy_id=policy.id,
        policy_number=str(policy.policy_number or "").strip() or None,
        policy_number_key=normalize_policy_number_for_matching(policy.policy_number),
        holder_name=str(holder_name or "").strip() or None,
        content_sha256=fingerprint.sha256,
        document_uid=fingerprint.document_uid,
        content_text=fingerprint.text,
        actor_user_id=actor.user_id if actor is not None else None,
        actor_email=actor.email if actor is not None else None,
    )
    session.add(row)
    return row
