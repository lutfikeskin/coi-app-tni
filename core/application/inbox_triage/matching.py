"""Match a COI request to a policy in the app and pre-check it. Code only, no AI.

The pre-check supports the back office's own check (policy active, coverages
right for the request); it never replaces it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy.orm import Session

from core import business_time
from core.application.document_issuances import holder_name_key
from core.application.policy_lifecycle import resolve_policy_status
from core.application.policy_query import PolicyQueryService
from core.database import CoiHolder, DocumentIssuance, Policy
from core.policy_limits import resolve_policy_limits

from .contracts import RequestDetails

NAME_CANDIDATE_LIMIT = 6
MIN_NAME_LENGTH = 3
EXPIRING_SOON_DAYS = 30


@dataclass
class MatchOutcome:
    status: str  # policy_number | name | ambiguous | not_found | no_details
    policy: Policy | None = None
    candidate_count: int = 0
    candidate_ids: list[int] = field(default_factory=list)


def compact_policy_number(value: str) -> str:
    return PolicyQueryService._compact_policy_number(value)


def match_policy(session: Session, details: RequestDetails) -> MatchOutcome:
    """Policy number first, then the insured's name or company. Reads only."""

    if not details.has_identifiers:
        return MatchOutcome("no_details")
    queries = PolicyQueryService(session)
    compact = compact_policy_number(details.policy_number)
    if len(compact) >= 4:
        exact = [
            policy
            for policy in queries.search_database_policies(details.policy_number, limit=10)
            if compact_policy_number(policy.policy_number or "") == compact
        ]
        if len(exact) == 1:
            return MatchOutcome("policy_number", exact[0], 1, [exact[0].id])
        if len(exact) > 1:
            return _ambiguous_or_single_active(exact, "policy_number")

    seen: dict[int, Policy] = {}
    for name in (details.insured_company, details.insured_name):
        name = (name or "").strip()
        if len(name) < MIN_NAME_LENGTH:
            continue
        for policy in queries.search_database_policies(name, limit=NAME_CANDIDATE_LIMIT):
            seen.setdefault(int(policy.id), policy)
    if not seen:
        return MatchOutcome("not_found")
    return _ambiguous_or_single_active(list(seen.values()), "name")


def _ambiguous_or_single_active(candidates: list[Policy], status: str) -> MatchOutcome:
    ids = [int(policy.id) for policy in candidates]
    if len(candidates) == 1:
        return MatchOutcome(status, candidates[0], 1, ids)
    active = [policy for policy in candidates if resolve_policy_status(policy) == "active"]
    if len(active) == 1:
        return MatchOutcome(status, active[0], len(candidates), ids)
    return MatchOutcome("ambiguous", None, len(candidates), ids)


def precheck(
    session: Session, policy: Policy, details: RequestDetails, *, today: date | None = None
) -> dict[str, Any]:
    """Facts the back office checks before issuing, as of today (Eastern)."""

    today = today or business_time.today()
    status = resolve_policy_status(policy, today=today)
    limits = resolve_policy_limits(policy)
    flags: list[str] = []
    if status != "active":
        flags.append("policy_not_active")
    days_left = (policy.expiration_date - today).days if policy.expiration_date else None
    if days_left is not None and 0 <= days_left <= EXPIRING_SOON_DAYS:
        flags.append("expires_soon")

    holder_key = holder_name_key(details.holder_name) if details.holder_name else ""
    on_policy_as = ""
    if holder_key:
        for interest in policy.additional_interests or []:
            if holder_name_key(interest.name) == holder_key:
                on_policy_as = str(interest.interest_type or "listed")
                break
    holder_saved = bool(
        holder_key
        and session.query(CoiHolder.id).filter(CoiHolder.name_key == holder_key).first() is not None
    )
    issued_before = bool(
        holder_key
        and session.query(DocumentIssuance.id)
        .filter(
            DocumentIssuance.policy_id == policy.id,
            DocumentIssuance.holder_name_key == holder_key,
        )
        .first()
        is not None
    )
    if details.interest_type == "additional_insured" and "additional insured" not in (
        on_policy_as.lower()
    ):
        # Progressive adds an Additional Insured by endorsement before a COI can show it.
        flags.append("new_additional_insured")
    if details.holder_name and not (on_policy_as or holder_saved or issued_before):
        flags.append("new_holder")

    return {
        "policy_status": status,
        "carrier": policy.carrier_name or "",
        "effective_date": policy.effective_date.isoformat() if policy.effective_date else "",
        "expiration_date": policy.expiration_date.isoformat() if policy.expiration_date else "",
        "days_left": days_left,
        "auto_liability": limits.auto_liability.amount,
        "general_liability": limits.general_liability.amount,
        "cargo": limits.cargo.amount,
        "has_physical_damage": limits.has_full_collision,
        "holder_on_policy_as": on_policy_as,
        "holder_saved": holder_saved,
        "issued_to_holder_before": issued_before,
        "flags": flags,
    }
