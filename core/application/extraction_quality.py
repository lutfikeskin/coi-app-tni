"""Read-only quality summaries derived from human review corrections."""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import case, func

from core.database import ExtractedField, ExtractionRun, Policy


class ExtractionQualityService:
    """Aggregate only durable reviewer corrections, never model confidence."""

    def __init__(self, session):
        self.session = session

    def correction_summary(self, days: int = 90) -> list[dict]:
        cutoff = datetime.utcnow() - timedelta(days=max(1, int(days)))
        repair_source = ExtractedField.provenance["repair_source"].as_string()
        rows = (
            self.session.query(
                Policy.carrier_name,
                ExtractionRun.document_type,
                ExtractionRun.resolved_policy_type,
                ExtractionRun.contract_version,
                ExtractedField.field_name,
                repair_source,
                func.count(ExtractedField.id),
                func.sum(case((ExtractedField.human_corrected.is_(True), 1), else_=0)),
            )
            .join(ExtractionRun, ExtractionRun.id == ExtractedField.extraction_run_id)
            .join(Policy, Policy.id == ExtractionRun.policy_id)
            .filter(ExtractionRun.completed_at >= cutoff)
            .group_by(
                Policy.carrier_name,
                ExtractionRun.document_type,
                ExtractionRun.resolved_policy_type,
                ExtractionRun.contract_version,
                ExtractedField.field_name,
                repair_source,
            )
            .order_by(func.count(ExtractedField.id).desc())
            .all()
        )
        return [
            {
                "carrier_name": carrier or "unknown",
                "document_type": document_type or "unknown",
                "policy_type": policy_type or "unknown",
                "contract_version": contract_version or "unknown",
                "field_name": field_name,
                "repair_source": repair_source or "model_output",
                "reviewed": int(reviewed or 0),
                "corrected": int(corrected or 0),
                "correction_rate": round((corrected or 0) / max(1, reviewed or 0), 4),
            }
            for carrier, document_type, policy_type, contract_version, field_name, repair_source, reviewed, corrected in rows
        ]
