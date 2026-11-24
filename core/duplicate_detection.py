from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy.orm import Session

from core.database import Policy
from utils.policy_number_utils import normalize_policy_number_for_matching

DEFAULT_TENANT_ID = 1


def normalize_policy_number(policy_number: Any) -> str | None:
    """Normalize policy numbers for duplicate matching without changing stored values."""
    return normalize_policy_number_for_matching(policy_number)


def _normalize_name(value: Any) -> str | None:
    if value is None:
        return None
    clean = re.sub(r"[^A-Z0-9]+", " ", str(value).upper()).strip()
    return re.sub(r"\s+", " ", clean) or None


def _coerce_date(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        pass
    for fmt in ("%m/%d/%Y", "%m-%d-%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _escape_like(token: str) -> str:
    return token.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _search_tokens(normalized_name: str, *, limit: int = 3) -> list[str]:
    tokens = [tok for tok in normalized_name.split(" ") if tok]
    # Prefer longest tokens first so SQL filtering is as selective as possible.
    tokens.sort(key=len, reverse=True)
    return tokens[:limit]


def _is_distinct_term(
    candidate: Policy,
    incoming_effective: date | None,
    incoming_expiration: date | None,
) -> bool:
    if (
        incoming_effective is None
        or incoming_expiration is None
        or candidate.effective_date is None
        or candidate.expiration_date is None
    ):
        return False
    return (
        incoming_effective >= candidate.expiration_date
        or incoming_expiration <= candidate.effective_date
    )


def _is_distinct_certificate(candidate: Policy, incoming_cert: str | None) -> bool:
    if not incoming_cert:
        return False
    existing_cert = normalize_policy_number(candidate.certificate_number)
    if not existing_cert:
        return False
    return existing_cert != incoming_cert


def _select_matching_candidate(
    candidates: list[Policy],
    *,
    effective_date: Any = None,
    expiration_date: Any = None,
    certificate_number: Any = None,
) -> Policy | None:
    if not candidates:
        return None
    incoming_eff = _coerce_date(effective_date)
    incoming_exp = _coerce_date(expiration_date)
    incoming_cert = normalize_policy_number(certificate_number)

    compatible: list[Policy] = []
    for candidate in candidates:
        if _is_distinct_certificate(candidate, incoming_cert):
            continue
        if _is_distinct_term(candidate, incoming_eff, incoming_exp):
            continue
        compatible.append(candidate)
    if not compatible:
        return None

    for candidate in compatible:
        same_dates = (
            incoming_eff is not None
            and incoming_exp is not None
            and candidate.effective_date == incoming_eff
            and candidate.expiration_date == incoming_exp
        )
        same_cert = (
            incoming_cert is not None
            and normalize_policy_number(candidate.certificate_number) == incoming_cert
        )
        if same_dates and (incoming_cert is None or same_cert):
            return candidate
    if incoming_cert is not None:
        for candidate in compatible:
            if normalize_policy_number(candidate.certificate_number) == incoming_cert:
                return candidate
    return compatible[0]


def _resolve_tenant_id(
    extraction_result: dict[str, Any],
    tenant_id: int | None,
) -> int:
    if tenant_id is not None:
        return int(tenant_id)
    for candidate in (
        extraction_result.get("tenant_id"),
        (extraction_result.get("policy") or {}).get("tenant_id"),
    ):
        if isinstance(candidate, int) and not isinstance(candidate, bool) and candidate > 0:
            return candidate
    return DEFAULT_TENANT_ID


def _policy_summary(policy: Policy | None) -> dict[str, Any] | None:
    if policy is None:
        return None
    return {
        "id": policy.id,
        "policy_number": policy.policy_number,
        "insured_name": policy.insured_name,
        "carrier_name": policy.carrier_name,
        "underwriter_name": policy.underwriter_name,
        "policy_type": policy.policy_type,
        "effective_date": str(policy.effective_date) if policy.effective_date else None,
        "expiration_date": str(policy.expiration_date) if policy.expiration_date else None,
        "status": policy.status,
        "policy_status": policy.policy_status,
    }


@dataclass
class DuplicateDetectionResult:
    status: str
    confidence: str
    recommended_action: str
    reason: str
    existing_policy: Policy | None = None

    def to_dict(self, include_policy: bool = False) -> dict[str, Any]:
        payload = {
            "status": self.status,
            "confidence": self.confidence,
            "recommended_action": self.recommended_action,
            "reason": self.reason,
            "existing_policy_id": self.existing_policy.id if self.existing_policy else None,
            "existing_policy": _policy_summary(self.existing_policy),
        }
        if include_policy:
            payload["_policy_object"] = self.existing_policy
        return payload


class DuplicateDetectionService:
    """Resolves policy duplicates without deciding how persistence should proceed."""

    def __init__(self, session: Session):
        self.session = session

    def find_policy_by_normalized_number(
        self,
        policy_number: Any,
        *,
        tenant_id: int = DEFAULT_TENANT_ID,
        effective_date: Any = None,
        expiration_date: Any = None,
        master_policy_number: Any = None,
        certificate_number: Any = None,
    ) -> Policy | None:
        _ = master_policy_number
        normalized = normalize_policy_number(policy_number)
        if not normalized:
            return None
        resolved_tenant_id = int(tenant_id)

        indexed_matches = (
            self.session.query(Policy)
            .filter(
                Policy.tenant_id == resolved_tenant_id,
                Policy.policy_number_normalized == normalized,
            )
            .order_by(Policy.effective_date.desc(), Policy.id.desc())
            .all()
        )
        matched = _select_matching_candidate(
            indexed_matches,
            effective_date=effective_date,
            expiration_date=expiration_date,
            certificate_number=certificate_number,
        )
        if matched is not None:
            return matched

        # Fallback ONLY for legacy/synthetic rows where policy_number_normalized
        # is still NULL (for example unit tests constructing Policy(...) directly).
        legacy_candidates = (
            self.session.query(Policy)
            .filter(
                Policy.tenant_id == resolved_tenant_id,
                Policy.policy_number_normalized.is_(None),
                Policy.policy_number.isnot(None),
            )
            .order_by(Policy.effective_date.desc(), Policy.id.desc())
            .all()
        )
        legacy_matches = [
            candidate
            for candidate in legacy_candidates
            if normalize_policy_number(candidate.policy_number) == normalized
        ]
        return _select_matching_candidate(
            legacy_matches,
            effective_date=effective_date,
            expiration_date=expiration_date,
            certificate_number=certificate_number,
        )

    def find_possible_related_policy(
        self,
        policy_payload: dict,
        *,
        tenant_id: int = DEFAULT_TENANT_ID,
    ) -> Policy | None:
        incoming_insured = _normalize_name(policy_payload.get("insured_name"))
        incoming_carrier = _normalize_name(policy_payload.get("carrier_name"))
        if not incoming_insured:
            return None

        resolved_tenant_id = int(tenant_id)
        query = self.session.query(Policy).filter(
            Policy.tenant_id == resolved_tenant_id,
            Policy.insured_name.isnot(None),
        )
        for token in _search_tokens(incoming_insured):
            query = query.filter(Policy.insured_name.ilike(f"%{_escape_like(token)}%", escape="\\"))
        if incoming_carrier:
            query = query.filter(Policy.carrier_name.isnot(None))
            for token in _search_tokens(incoming_carrier, limit=1):
                query = query.filter(
                    Policy.carrier_name.ilike(f"%{_escape_like(token)}%", escape="\\")
                )

        candidates = query.order_by(Policy.effective_date.desc(), Policy.id.desc()).all()
        for candidate in candidates:
            if _normalize_name(candidate.insured_name) != incoming_insured:
                continue
            if incoming_carrier and _normalize_name(candidate.carrier_name) == incoming_carrier:
                return candidate
            if not incoming_carrier:
                return candidate
        return None

    def analyze_payload(
        self,
        extraction_result: dict,
        *,
        tenant_id: int | None = None,
    ) -> DuplicateDetectionResult:
        policy_payload = extraction_result.get("policy") or {}
        policy_number = policy_payload.get("policy_number")
        if not normalize_policy_number(policy_number):
            return DuplicateDetectionResult(
                status="missing_policy_number",
                confidence="low",
                recommended_action="review",
                reason="Incoming policy has no usable policy number.",
            )

        resolved_tenant_id = _resolve_tenant_id(extraction_result, tenant_id)
        existing = self.find_policy_by_normalized_number(
            policy_number,
            tenant_id=resolved_tenant_id,
            effective_date=policy_payload.get("effective_date"),
            expiration_date=policy_payload.get("expiration_date"),
            master_policy_number=policy_payload.get("master_policy_number"),
            certificate_number=policy_payload.get("certificate_number"),
        )
        if not existing:
            possible_related = self.find_possible_related_policy(
                policy_payload,
                tenant_id=resolved_tenant_id,
            )
            if possible_related:
                return DuplicateDetectionResult(
                    status="possible_related_policy",
                    confidence="medium",
                    recommended_action="review",
                    reason=(
                        "No matching policy number was found, but another policy has the same insured"
                        " and may be related."
                    ),
                    existing_policy=possible_related,
                )
            return DuplicateDetectionResult(
                status="no_match",
                confidence="high",
                recommended_action="create_new",
                reason="No existing policy has the same normalized policy number.",
            )

        incoming_carrier = _normalize_name(policy_payload.get("carrier_name"))
        existing_carrier = _normalize_name(existing.carrier_name)
        incoming_insured = _normalize_name(policy_payload.get("insured_name"))
        existing_insured = _normalize_name(existing.insured_name)
        conflict_fields = []

        if incoming_carrier and existing_carrier and incoming_carrier != existing_carrier:
            conflict_fields.append("carrier_name")
        if incoming_insured and existing_insured and incoming_insured != existing_insured:
            conflict_fields.append("insured_name")

        if conflict_fields:
            return DuplicateDetectionResult(
                status="exact_number_carrier_conflict",
                confidence="medium",
                recommended_action="review",
                reason=(
                    "Policy number matches an existing record, but "
                    f"{', '.join(conflict_fields)} differs."
                ),
                existing_policy=existing,
            )

        return DuplicateDetectionResult(
            status="exact_policy_match",
            confidence="high",
            recommended_action="update_existing",
            reason="Policy number matches an existing policy.",
            existing_policy=existing,
        )
