"""Canonical bounded policy search and active-policy resolution."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from core.constants import POLICY_SEARCH_PAGE_LIMIT
from core.database import Policy

if TYPE_CHECKING:
    from core.application.protocols import PolicyQueryPort


@dataclass(frozen=True)
class PolicySearchSelection:
    term: str | None = None
    policy_id: int | None = None


@dataclass(frozen=True)
class BoundedPolicySearchResult:
    policies: list[Policy]
    total: int
    term: str | None


@dataclass(frozen=True)
class ActivePolicyResult:
    policy: Policy | None
    error: str | None


def _inject_focus_policy(
    policies: list[Policy],
    focus: Policy | None,
    *,
    limit: int,
) -> list[Policy]:
    if focus is None:
        return policies
    if any(policy.id == focus.id for policy in policies):
        return policies
    return [focus] + [policy for policy in policies if policy.id != focus.id][: limit - 1]


def bounded_policy_search(
    service: PolicyQueryPort,
    term: str | None,
    *,
    focus_policy_id: int | None = None,
    limit: int = POLICY_SEARCH_PAGE_LIMIT,
    eager: bool = False,
) -> BoundedPolicySearchResult:
    """Search policies with a page limit and optionally prepend a focused policy."""
    cleaned_term = term.strip() if term else None
    policies = list(service.search_policies(cleaned_term, limit=limit, eager=eager))
    total = service.count_policies(cleaned_term)

    if focus_policy_id is not None:
        focus = service.get_policy_by_id(focus_policy_id)
        policies = _inject_focus_policy(policies, focus, limit=limit)

    return BoundedPolicySearchResult(
        policies=policies,
        total=total,
        term=cleaned_term,
    )


def _policy_from_list_or_service(
    service: PolicyQueryPort,
    policy_id: int,
    policies: list[Policy],
) -> Policy | None:
    for policy in policies:
        if policy.id == policy_id:
            return policy
    return service.get_policy_by_id(policy_id)


def resolve_active_policy(
    service: PolicyQueryPort,
    selection: PolicySearchSelection,
    result: BoundedPolicySearchResult,
    *,
    focus_policy_id: int | None = None,
) -> ActivePolicyResult:
    """Resolve the single active policy from widget selection and bounded search."""
    if selection.policy_id is not None:
        policy = _policy_from_list_or_service(
            service,
            selection.policy_id,
            result.policies,
        )
        if policy is not None:
            return ActivePolicyResult(policy=policy, error=None)

    if focus_policy_id is not None:
        policy = _policy_from_list_or_service(
            service,
            focus_policy_id,
            result.policies,
        )
        if policy is not None:
            return ActivePolicyResult(policy=policy, error=None)

    if selection.term:
        if len(result.policies) == 1:
            return ActivePolicyResult(policy=result.policies[0], error=None)
        if len(result.policies) > 1:
            return ActivePolicyResult(
                policy=None,
                error="Multiple policies match. Pick one from the search dropdown above.",
            )
        return ActivePolicyResult(
            policy=None,
            error=(
                "No policies match this search. Try a policy number, insured name, VIN, "
                "or Additional Interest."
            ),
        )

    return ActivePolicyResult(
        policy=None,
        error="Search and select a policy above to create a COI.",
    )
