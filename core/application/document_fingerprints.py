"""Fingerprints that prove which issued documents were changed after delivery.

Each delivered PDF gets an invisible document id in its metadata when it is
generated. When the PDF is issued, its exact SHA-256 and normalized page text
are stored on the issuance row. A copy sent back later is genuine only when its
hash matches; otherwise its text is compared with the issued text. The hidden id
only helps find the original record and is never treated as proof.
"""

from __future__ import annotations

import hashlib
import io
import logging
from dataclasses import dataclass
from uuid import uuid4

import pypdf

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
