"""Check whether a returned PDF is a document this agency issued, unchanged.

Only the SHA-256 of the exact delivered bytes proves a copy is genuine. When it
does not match, the hidden document id (or a policy number in the text) finds
the issuance it was most likely made from, and the issued text is compared
line by line with the copy's text so staff can show what was changed.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.application.document_fingerprints import normalized_text, pdf_sha256, read_document_id
from core.database import DocumentIssuance, Policy

VerificationStatus = Literal["genuine", "modified", "not_found", "no_text"]
MatchedBy = Literal["hash", "document_id", "policy_number", ""]

# A policy-number match must share most of its text to count as the source.
MIN_TEXT_SIMILARITY = 0.5
MAX_CANDIDATES = 200
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9\-/.]{3,39}")


@dataclass(frozen=True)
class IssuedDocument:
    issuance_id: int
    document_kind: str
    issued_at: datetime
    holder_name: str
    delivery_channel: str
    actor_email: str
    policy_id: int | None
    policy_number: str
    insured_name: str


@dataclass(frozen=True)
class TextChange:
    issued: tuple[str, ...]
    received: tuple[str, ...]


@dataclass(frozen=True)
class VerificationResult:
    status: VerificationStatus
    matched_by: MatchedBy = ""
    issued: IssuedDocument | None = None
    issue_count: int = 0
    changes: tuple[TextChange, ...] = ()
    similarity: float = 0.0
    issued_text: str = ""

    @property
    def changed_lines(self) -> tuple[str, ...]:
        """Lines on the checked copy that differ from the issued text."""
        return tuple(line for change in self.changes for line in change.received)


class DocumentVerificationService:
    def __init__(self, session: Session, *, tenant_id: int):
        self.session = session
        self.tenant_id = int(tenant_id)

    def verify(self, pdf: bytes) -> VerificationResult:
        exact = self._issuances(DocumentIssuance.content_sha256 == pdf_sha256(pdf))
        if exact:
            return VerificationResult(
                status="genuine",
                matched_by="hash",
                issued=self._issued(exact[0]),
                issue_count=len(exact),
                similarity=1.0,
            )

        text = normalized_text(pdf)
        document_uid = read_document_id(pdf)
        received = text.split("\n") if text else []
        if document_uid:
            candidates = self._issuances(DocumentIssuance.document_uid == document_uid)
            if candidates:
                return self._compare(candidates, received, matched_by="document_id")
        if not text:
            return VerificationResult(status="no_text")
        candidates = self._issuances_for_policy_numbers(text)
        result = self._compare(candidates, received, matched_by="policy_number")
        if result.similarity < MIN_TEXT_SIMILARITY:
            return VerificationResult(status="not_found")
        return result

    def _compare(
        self, candidates: list[DocumentIssuance], received: list[str], *, matched_by: MatchedBy
    ) -> VerificationResult:
        best: tuple[float, DocumentIssuance, list[str]] | None = None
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
            issue_count=len(candidates) if matched_by == "document_id" else 0,
            changes=_changes(issued, received),
            similarity=ratio,
            issued_text=row.content_text or "",
        )

    def _issuances(self, condition) -> list[DocumentIssuance]:
        return list(
            self.session.scalars(
                select(DocumentIssuance)
                .where(DocumentIssuance.tenant_id == self.tenant_id, condition)
                .order_by(DocumentIssuance.issued_at, DocumentIssuance.id)
                .limit(MAX_CANDIDATES)
            )
        )

    def _issuances_for_policy_numbers(self, text: str) -> list[DocumentIssuance]:
        tokens = {match.group(0) for match in _TOKEN.finditer(text)}
        if not tokens:
            return []
        return list(
            self.session.scalars(
                select(DocumentIssuance)
                .join(Policy, Policy.id == DocumentIssuance.policy_id)
                .where(
                    DocumentIssuance.tenant_id == self.tenant_id,
                    DocumentIssuance.content_text.is_not(None),
                    Policy.policy_number.in_(sorted(tokens)),
                )
                .order_by(DocumentIssuance.issued_at.desc(), DocumentIssuance.id.desc())
                .limit(MAX_CANDIDATES)
            )
        )

    def _issued(self, row: DocumentIssuance) -> IssuedDocument:
        policy = row.policy
        return IssuedDocument(
            issuance_id=int(row.id),
            document_kind=str(row.document_kind),
            issued_at=row.issued_at,
            holder_name=str(row.holder_name or ""),
            delivery_channel=str(row.delivery_channel or ""),
            actor_email=str(row.actor_email or ""),
            policy_id=row.policy_id,
            policy_number=str(policy.policy_number or "") if policy is not None else "",
            insured_name=str(policy.insured_name or "") if policy is not None else "",
        )


def _changes(issued: list[str], received: list[str]) -> tuple[TextChange, ...]:
    matcher = difflib.SequenceMatcher(None, issued, received, autojunk=False)
    return tuple(
        TextChange(issued=tuple(issued[i1:i2]), received=tuple(received[j1:j2]))
        for tag, i1, i2, j1, j2 in matcher.get_opcodes()
        if tag != "equal"
    )
