"""Persist extraction document provenance rows."""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime
from typing import Any

from core.database import Document, ExtractedField, Policy, PolicyTerm
from core.application.extraction_corrections import is_human_correction
from core.application.extraction_runs import ExtractionRunService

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


def _repair_source(evidence_items: Any) -> str:
    """Return a bounded provenance category, never reviewer or PDF text."""
    sources = {
        str(item.get("source"))
        for item in (evidence_items or [])
        if isinstance(item, dict)
        and item.get("source")
        and item.get("source") != "local_exact_match"
    }
    return ",".join(sorted(sources)) or "model_output"


def _coverage_repair_source(extraction_result: dict, evidence: dict) -> str:
    sources = set()
    for item in evidence.get("coverages") or []:
        if isinstance(item, dict) and item.get("source"):
            sources.add(str(item["source"]))
    audit = extraction_result.get("extraction_audit") or {}
    for key in (
        "general_liability_text_limits",
        "memo_cargo_reefer",
        "memo_physical_damage",
        "coverage_text_candidates",
    ):
        if audit.get(key):
            sources.add(key)
    return ",".join(sorted(sources)) or "model_output"


class DocumentProvenanceService:
    def __init__(self, session):
        self.session = session

    def persist_extraction_document(
        self,
        policy: Policy,
        extraction_result: dict,
        *,
        source_channel: str = "extraction",
        original_extraction_result: dict | None = None,
        tenant_id: int | None = None,
    ) -> Document | None:
        policy_block = extraction_result.get("policy") or {}
        original_result = original_extraction_result or extraction_result.get("_original_extraction_result") or extraction_result
        original_policy = original_result.get("policy") or {}
        if not policy_block and not extraction_result.get("classification"):
            return None

        content_digest = extraction_result.get("_source_document_sha256") or original_result.get("_source_document_sha256")
        if not content_digest:
            digest_source = {
                "policy_number": policy_block.get("policy_number") or policy.policy_number,
                "insured_name": policy_block.get("insured_name") or policy.insured_name,
                "classification": extraction_result.get("classification"),
            }
            content_digest = _stable_digest(digest_source)
        run_id = extraction_result.get("_extraction_run_id") or original_result.get("_extraction_run_id")
        existing = (
            self.session.query(Document)
            .filter_by(policy_id=policy.id, sha256=content_digest)
            .first()
        )
        if existing is not None and not run_id:
            # Preserve the prior idempotent behavior for manual and legacy save
            # paths that do not originate from a durable pipeline run.
            return existing
        if existing is not None:
            document = existing
        else:
            resolved_tenant_id = tenant_id
            if resolved_tenant_id is None and policy.policy_term_id:
                term = self.session.get(PolicyTerm, int(policy.policy_term_id))
                resolved_tenant_id = int(term.tenant_id) if term is not None else None
            if resolved_tenant_id is None:
                resolved_tenant_id = DEFAULT_TENANT_ID
            document = Document(
                tenant_id=resolved_tenant_id,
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

        if run_id:
            ExtractionRunService(self.session).apply_run_entity_links(
                int(run_id),
                document.id,
                policy.id,
                commit=False,
            )

        confidences = original_policy.get("field_confidences") or policy.field_confidences or {}
        if isinstance(confidences, str):
            try:
                confidences = json.loads(confidences)
            except json.JSONDecodeError:
                confidences = {}

        evidence = original_result.get("field_evidence") or {}
        existing_run_rows = []
        if run_id:
            existing_run_rows = (
                self.session.query(ExtractedField)
                .filter_by(document_id=document.id, extraction_run_id=int(run_id))
                .all()
            )
        for row in existing_run_rows:
            self.session.delete(row)

        for field_name in TRACKED_POLICY_FIELDS:
            value = getattr(policy, field_name, None)
            if value is None:
                value = policy_block.get(field_name)
            raw_value = original_policy.get(field_name)
            if value is None and raw_value is None:
                continue
            raw_safe = _json_safe_value(raw_value)
            normalized_safe = _json_safe_value(value)
            self.session.add(
                ExtractedField(
                    document_id=document.id,
                    extraction_run_id=int(run_id) if run_id else None,
                    field_name=field_name,
                    raw_value={"value": raw_safe},
                    normalized_value={"value": normalized_safe},
                    confidence=confidences.get(field_name) or confidences.get(f"{field_name}_confidence"),
                    provenance={
                        "source": source_channel,
                        "run_id": int(run_id) if run_id else None,
                        "evidence": evidence.get(field_name) or [],
                        "repair_source": _repair_source(evidence.get(field_name)),
                    },
                    human_corrected=is_human_correction(field_name, raw_safe, normalized_safe),
                )
            )

        coverages = extraction_result.get("coverages") or []
        raw_coverages = original_result.get("coverages") or []
        if coverages or raw_coverages:
            self.session.add(
                ExtractedField(
                    document_id=document.id,
                    extraction_run_id=int(run_id) if run_id else None,
                    field_name="coverages",
                    raw_value={"items": raw_coverages},
                    normalized_value={"items": coverages},
                    confidence=None,
                    provenance={
                        "source": source_channel,
                        "run_id": int(run_id) if run_id else None,
                        "evidence": evidence.get("coverages") or [],
                        "repair_source": _coverage_repair_source(extraction_result, evidence),
                    },
                    human_corrected=is_human_correction("coverages", raw_coverages, coverages),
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
