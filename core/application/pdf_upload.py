"""Secure PDF ingest helpers for quarantined processing artifacts."""

from __future__ import annotations

import hashlib
import io
import re
from dataclasses import dataclass
from uuid import uuid4

import pypdf

from core.application.artifact_storage import ArtifactStore, StoredArtifact
from core.application.errors import PayloadTooLargeError, UnsupportedMediaError

DEFAULT_MAX_PDF_BYTES = 25 * 1024 * 1024
DEFAULT_MAX_PDF_PAGES = 10
PDF_MAGIC = b"%PDF"
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass(frozen=True)
class QuarantinedPdfUpload:
    storage_key: str
    stored: StoredArtifact
    display_filename: str
    content_type: str
    sha256: str
    byte_count: int


def sanitize_pdf_filename(filename: str | None) -> str:
    raw = (filename or "document.pdf").strip().replace("\\", "/").split("/")[-1]
    cleaned = _SAFE_NAME_RE.sub("_", raw).strip("._") or "document.pdf"
    if not cleaned.lower().endswith(".pdf"):
        cleaned = f"{cleaned}.pdf"
    return cleaned[:180]


def validate_pdf_magic_and_type(*, head: bytes, content_type: str | None) -> None:
    if not head.startswith(PDF_MAGIC):
        raise UnsupportedMediaError("Only PDF documents are accepted.")
    normalized = (content_type or "").split(";")[0].strip().lower()
    if normalized and normalized not in {"application/pdf", "application/x-pdf"}:
        raise UnsupportedMediaError("Only PDF documents are accepted.")


def validate_pdf_structure(content: bytes, *, max_pages: int = DEFAULT_MAX_PDF_PAGES) -> int:
    """Reject encrypted or oversize-page PDFs before Gemini extraction."""

    try:
        reader = pypdf.PdfReader(io.BytesIO(content))
    except Exception as exc:
        raise UnsupportedMediaError("The PDF could not be parsed.") from exc
    if getattr(reader, "is_encrypted", False):
        raise UnsupportedMediaError("Encrypted PDFs are not accepted.")
    page_count = len(reader.pages)
    validate_pdf_page_count(page_count, max_pages=max_pages)
    return page_count


def validate_pdf_page_count(page_count: int, *, max_pages: int = DEFAULT_MAX_PDF_PAGES) -> None:
    if page_count < 1:
        raise UnsupportedMediaError("The PDF has no readable pages.")
    if page_count > max_pages:
        raise UnsupportedMediaError(
            f"This PDF contains {page_count} pages. The maximum is {max_pages} pages. "
            "Please upload the declarations and relevant coverage schedules, including "
            "any endorsements that change the limits."
        )


def read_upload_bytes(
    chunks,
    *,
    max_bytes: int = DEFAULT_MAX_PDF_BYTES,
    content_type: str | None = None,
) -> tuple[bytes, str]:
    """Read a streaming upload with size and magic-byte gates."""

    digest = hashlib.sha256()
    parts: list[bytes] = []
    total = 0
    magic_checked = False
    for chunk in chunks:
        if not chunk:
            continue
        total += len(chunk)
        if total > max_bytes:
            raise PayloadTooLargeError(f"PDFs are limited to {max_bytes} bytes.")
        if not magic_checked:
            head = b"".join(parts) + chunk
            if len(head) >= 4 or total == len(chunk):
                validate_pdf_magic_and_type(head=head[:8], content_type=content_type)
                magic_checked = True
        parts.append(chunk)
        digest.update(chunk)
    if total == 0:
        raise UnsupportedMediaError("Only PDF documents are accepted.")
    if not magic_checked:
        validate_pdf_magic_and_type(head=b"".join(parts)[:8], content_type=content_type)
    return b"".join(parts), digest.hexdigest()


def store_quarantine_pdf(
    artifact_store: ArtifactStore,
    *,
    content: bytes,
    sha256: str,
    filename: str | None,
    content_type: str | None = "application/pdf",
    max_bytes: int = DEFAULT_MAX_PDF_BYTES,
) -> QuarantinedPdfUpload:
    if len(content) > max_bytes:
        raise PayloadTooLargeError(f"PDFs are limited to {max_bytes} bytes.")
    validate_pdf_magic_and_type(head=content[:8], content_type=content_type)
    display_filename = sanitize_pdf_filename(filename)
    storage_key = f"uploads/{uuid4()}/{display_filename}"
    stored = artifact_store.put(
        storage_key,
        content,
        content_type="application/pdf",
    )
    if stored.checksum_sha256.lower() != sha256.lower():
        # Prefer the store's digest when present; keep caller digest for fingerprinting.
        sha256 = stored.checksum_sha256.lower()
    return QuarantinedPdfUpload(
        storage_key=storage_key,
        stored=stored,
        display_filename=display_filename,
        content_type="application/pdf",
        sha256=sha256.lower(),
        byte_count=stored.size_bytes,
    )
