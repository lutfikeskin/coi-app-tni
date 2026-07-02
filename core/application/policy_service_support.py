"""Shared helpers for policy query and persistence services."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from core.audit import AuditActor, AuditService
from core.database import Customer, Policy
from core.logger import logger
from core.telemetry import TelemetryService

CRITICAL_CONFIDENCE_FIELDS = (
    "carrier_name",
    "policy_number",
    "effective_date",
    "expiration_date",
    "liability_limit",
    "cargo_limit",
    "premium",
    "insured_name",
)

REQUIRED_FOR_COI = (
    "carrier_name",
    "policy_number",
    "effective_date",
    "expiration_date",
    "insured_name",
    "liability_limit",
)
RECOMMENDED_FOR_COI = ("naic_number", "insured_address", "cargo_limit")
RELATIONSHIP_SCORE_THRESHOLD = 0.5
RELATIONSHIP_CANDIDATE_LIMIT = 3


@dataclass
class PolicySaveContext:
    """Context for unified new-policy finalize (extraction or manual)."""

    source: str
    extraction_result: dict
    link_customer: bool = True


def build_manual_extraction_result(policy_payload: dict) -> dict:
    """Synthetic extraction-shaped payload for manual policy entry saves."""
    return {
        "policy": policy_payload,
        "classification": {
            "document_type": "manual_entry",
            "policy_type": policy_payload.get("policy_type"),
        },
        "classification_signals": policy_payload.get("classification_signals", ["Manual Entry"]),
    }


def field_confidences_from_extraction(extraction_result: dict) -> dict[str, str]:
    policy_payload = extraction_result.get("policy", {}) if isinstance(extraction_result, dict) else {}
    if not isinstance(policy_payload, dict):
        return {}
    return {
        key.replace("_confidence", ""): value
        for key, value in policy_payload.items()
        if isinstance(key, str) and key.endswith("_confidence")
    }


def extract_field_confidences(policy_data: dict) -> dict | None:
    if not isinstance(policy_data, dict):
        return None
    confidences: dict[str, str] = {}
    explicit = policy_data.get("field_confidences")
    if isinstance(explicit, dict):
        for field, raw_conf in explicit.items():
            if not isinstance(field, str):
                continue
            conf = clean_text(raw_conf)
            if conf in {"high", "medium", "low"}:
                confidences[field] = conf
    for field in CRITICAL_CONFIDENCE_FIELDS:
        raw_conf = policy_data.get(f"{field}_confidence")
        conf = clean_text(raw_conf)
        if conf not in {"high", "medium", "low"}:
            continue
        confidences[field] = conf
    return confidences or None


def clean_text(value):
    if value is None:
        return None
    if not isinstance(value, str):
        return value
    compact = " ".join(value.replace("\u200b", "").split()).strip()
    if not compact:
        return None
    if compact.lower() in {"null", "none", "n/a", "-"}:
        return None
    return compact


def clean_limit_text(value):
    text = clean_text(value)
    if text is None:
        return None
    normalized = text.replace("Cargo w/", "Cargo w /").replace("Deductible", "Deductible")
    normalized = re.sub(r"\s+", " ", normalized).strip()
    return normalized


def merge_coi_policy_rows(rows: list[dict]) -> dict:
    merged: dict = {}
    merged_limits: dict = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        for key in (
            "policy_type",
            "carrier_name",
            "carrier_name_confidence",
            "naic_number",
            "policy_number",
            "policy_number_confidence",
            "effective_date",
            "effective_date_confidence",
            "expiration_date",
            "expiration_date_confidence",
            "insured_name",
            "insured_name_confidence",
            "premium",
            "premium_confidence",
        ):
            val = clean_text(row.get(key))
            if val is not None and merged.get(key) in (None, ""):
                merged[key] = val
        limits = row.get("limits") if isinstance(row.get("limits"), dict) else {}
        for limit_key, limit_val in limits.items():
            clean_limit = clean_limit_text(limit_val)
            if clean_limit is not None and merged_limits.get(limit_key) in (None, ""):
                merged_limits[limit_key] = clean_limit
    merged["limits"] = merged_limits
    return merged


def classify_update(existing, new_policy) -> str:
    """For same-policy-number cases."""
    old_eff = existing.effective_date
    old_exp = existing.expiration_date
    new_eff = new_policy.effective_date

    if not new_eff or not old_eff:
        return "mid_term_change"

    if old_exp and abs((new_eff - old_exp).days) <= 1:
        return "renewal"

    if new_eff == old_eff:
        return "mid_term_change"

    if old_eff <= new_eff <= (old_exp or new_eff):
        return "mid_term_change"

    return "mid_term_change"


def score_policy_relationship(existing, extraction_result):
    p = extraction_result.get("policy", {})
    score = 0.0
    relationship_type = "same_customer_new_policy"

    new_name = (p.get("insured_name") or "").lower().strip()
    old_name = (existing.insured_name or "").lower().strip()
    if new_name and old_name and new_name == old_name:
        score += 0.4
    elif new_name and old_name and (new_name in old_name or old_name in new_name):
        score += 0.2

    try:
        new_eff_str = p.get("effective_date")
        if new_eff_str and existing.expiration_date:
            new_eff = datetime.strptime(str(new_eff_str), "%Y-%m-%d").date()
            days_gap = (new_eff - existing.expiration_date).days
            if 0 <= days_gap <= 1:
                score += 0.4
                relationship_type = "renewal"
            elif 1 < days_gap <= 90:
                score += 0.2
                relationship_type = "canceled_replaced"
            elif days_gap < 0:
                score += 0.1
                relationship_type = "rewrite"
    except (ValueError, TypeError):
        pass

    new_type = extraction_result.get("classification", {}).get("policy_type")
    if new_type and new_type == existing.policy_type:
        score += 0.1
    else:
        relationship_type = "same_customer_new_policy"

    return min(score, 1.0), relationship_type


def record_carrier_profile_if_high_confidence(extraction_result: dict, policy: Policy) -> None:
    try:
        from modules.extraction.knowledge_base import CarrierKnowledgeBase

        field_confs = field_confidences_from_extraction(extraction_result)
        if not field_confs:
            return
        overall_high = sum(1 for v in field_confs.values() if v == "high")
        if overall_high < len(field_confs) * CarrierKnowledgeBase.HIGH_OVERALL_THRESHOLD:
            return
        kb = CarrierKnowledgeBase()
        kb.record_successful_extraction(
            carrier_name=policy.carrier_name,
            document_type=policy.document_type,
            policy_type=policy.policy_type,
            field_confidences=field_confs,
        )
    except Exception as exc:
        logger.warning(f"Carrier profile update skipped: {exc}")


def record_policy_event(
    telemetry: TelemetryService,
    audit: AuditService,
    actor: AuditActor | None,
    event_name: str,
    *,
    status: str = "success",
    policy: Policy | None = None,
    correlation_id: str | None = None,
    metadata: dict | None = None,
    duration_ms: int | None = None,
    count_value: int | None = None,
) -> None:
    object_id = getattr(policy, "id", None) if policy is not None else None
    telemetry.record_event(
        event_name,
        category="policy",
        status=status,
        correlation_id=correlation_id,
        object_type="policy" if policy is not None else None,
        object_id=object_id,
        duration_ms=duration_ms,
        count_value=count_value,
        metadata=metadata or {},
    )
    action_map = {
        "policy_saved": "policy.created",
        "policy_updated": "policy.updated",
        "policy_manual_updated": "policy.manual_updated",
        "policy_manual_update_noop": "policy.manual_update_noop",
        "policy_save_skipped_duplicate": "policy.save_skipped_duplicate",
    }
    audit.record(
        action_map.get(event_name, event_name.replace("_", ".")),
        category="policy",
        outcome=status,
        actor=actor,
        correlation_id=correlation_id,
        object_type="policy" if policy is not None else None,
        object_id=object_id,
        metadata=metadata or {},
    )


def customer_has_manual_value(customer: Customer) -> bool:
    if customer.primary_email or customer.primary_phone:
        return True
    for entity in customer.entities or []:
        if (entity.source or "").lower() == "manual":
            return True
    return False


def delete_orphan_customer_if_safe(session, customer_id: int | None) -> dict:
    if not customer_id:
        return {"deleted": False, "reason": "no_customer"}
    customer = session.get(Customer, customer_id)
    if not customer:
        return {"deleted": False, "reason": "missing_customer"}
    from core.database import Policy

    remaining = session.query(Policy).filter(Policy.customer_id == customer_id).count()
    if remaining:
        return {"deleted": False, "reason": "has_policies", "customer_name": customer.full_name}
    if customer_has_manual_value(customer):
        return {"deleted": False, "reason": "manual_or_contact_data", "customer_name": customer.full_name}
    customer_name = customer.full_name
    session.delete(customer)
    return {"deleted": True, "reason": "orphan_extraction_profile", "customer_name": customer_name}


def compute_completeness_score(policy_data, document_type):
    payload = policy_data if isinstance(policy_data, dict) else {}

    def _is_missing(field_name: str) -> bool:
        value = payload.get(field_name)
        clean = clean_text(value)
        return clean in (None, "")

    missing_required = [field for field in REQUIRED_FOR_COI if _is_missing(field)]
    missing_recommended = [field for field in RECOMMENDED_FOR_COI if _is_missing(field)]
    raw_score = 100 - (20 * len(missing_required)) - (5 * len(missing_recommended))
    score = max(0, raw_score)
    return {
        "score": score,
        "coi_ready": len(missing_required) == 0,
        "missing_required": missing_required,
        "missing_recommended": missing_recommended,
        "document_type": document_type,
    }
