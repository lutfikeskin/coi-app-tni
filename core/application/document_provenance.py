"""Persist extraction document provenance rows."""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime
from typing import Any

from core.database import Document, ExtractedField, Policy

DEFAULT_TENANT_ID = 1

TRACKED_POLICY_FIELDS = (
    "insured_name",
    "business_name",
    "policy_number",
    "carrier_name",
    "underwriter_name",
    "naic_number",
    "effective_date",
    "expiration_date",
    "premium",
)


def _stable_digest(payload: dict) -> str:
    encoded = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _json_safe_value(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


class DocumentProvenanceService:
    def __init__(self, session):
        self.session = session

    def persist_extraction_document(
        self,
        policy: Policy,
        extraction_result: dict,
        *,
        source_channel: str = "extraction",
    ) -> Document | None:
        policy_block = extraction_result.get("policy") or {}
        if not policy_block and not extraction_result.get("classification"):
            return None

        digest_source = {
            "policy_number": policy.policy_number,
            "insured_name": policy.insured_name,
            "classification": extraction_result.get("classification"),
            "policy": policy_block,
        }
        content_digest = _stable_digest(digest_source)
        existing = (
            self.session.query(Document)
            .filter_by(policy_id=policy.id, sha256=content_digest)
            .first()
        )
        if existing is not None:
            return existing

        document = Document(
            tenant_id=DEFAULT_TENANT_ID,
            sha256=content_digest,
            document_type=(extraction_result.get("classification") or {}).get("document_type")
            or policy.document_type
            or "policy_declaration",
            source_channel=source_channel,
            storage_path=extraction_result.get("_source_filename"),
            parse_status="extracted",
            review_status="completed",
            policy_id=policy.id,
            policy_term_id=policy.policy_term_id,
        )
        self.session.add(document)
        self.session.flush()

        confidences = policy.field_confidences or extraction_result.get("policy", {}).get("field_confidences") or {}
        if isinstance(confidences, str):
            try:
                confidences = json.loads(confidences)
            except json.JSONDecodeError:
                confidences = {}

        for field_name in TRACKED_POLICY_FIELDS:
            value = getattr(policy, field_name, None)
            if value is None:
                value = policy_block.get(field_name)
            if value is None:
                continue
            self.session.add(
                ExtractedField(
                    document_id=document.id,
                    field_name=field_name,
                    raw_value={"value": _json_safe_value(value)},
                    normalized_value={"value": _json_safe_value(value)},
                    confidence=confidences.get(field_name) or confidences.get(f"{field_name}_confidence"),
                    provenance={"source": source_channel},
                    human_corrected=False,
                )
            )

        coverages = extraction_result.get("coverages") or []
        if coverages:
            self.session.add(
                ExtractedField(
                    document_id=document.id,
                    field_name="coverages",
                    raw_value={"items": coverages},
                    normalized_value={"count": len(coverages)},
                    confidence=None,
                    provenance={"source": source_channel},
                    human_corrected=False,
                )
            )

        return document

    def field_confidence_map(self, policy_id: int) -> dict[str, Any]:
        document = (
            self.session.query(Document)
            .filter_by(policy_id=policy_id)
            .order_by(Document.received_at.desc(), Document.id.desc())
            .first()
        )
        if not document:
            return {}
        rows = (
            self.session.query(ExtractedField)
            .filter_by(document_id=document.id)
            .all()
        )
        return {
            row.field_name: row.confidence
            for row in rows
            if row.confidence
        }
