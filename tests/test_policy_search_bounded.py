from types import SimpleNamespace

from core.constants import POLICY_SEARCH_PAGE_LIMIT
from core.policy_search import (
    ActivePolicyResult,
    BoundedPolicySearchResult,
    PolicySearchSelection,
    bounded_policy_search,
    resolve_active_policy,
)


class _FakePolicyService:
    def __init__(self, results, total, by_id=None):
        self.results = list(results)
        self.total = total
        self.by_id = by_id or {}
        self.calls = []

    def search_policies(self, term, *, limit, eager=False):
        self.calls.append(("search", term, limit, eager))
        return list(self.results)

    def count_policies(self, term):
        self.calls.append(("count", term))
        return self.total

    def get_policy_by_id(self, policy_id):
        self.calls.append(("get", policy_id))
        return self.by_id.get(policy_id)


def _policy(policy_id, number, insured):
    return SimpleNamespace(
        id=policy_id,
        policy_number=number,
        insured_name=insured,
        carrier_name="Carrier",
    )


def test_bounded_policy_search_passes_term_and_limit():
    match = _policy(1, "MATCH-1", "Matched Insured")
    service = _FakePolicyService([match], 1)

    result = bounded_policy_search(service, "MATCH")

    assert result == BoundedPolicySearchResult(policies=[match], total=1, term="MATCH")
    assert service.calls[:2] == [
        ("search", "MATCH", POLICY_SEARCH_PAGE_LIMIT, False),
        ("count", "MATCH"),
    ]


def test_bounded_policy_search_injects_focus_policy_outside_page():
    recent = [_policy(i, f"RECENT-{i}", f"Insured {i}") for i in range(1, 101)]
    requested = _policy(999, "ARCHIVE-999", "Archived Insured")
    service = _FakePolicyService(recent, 250, by_id={999: requested})

    result = bounded_policy_search(service, None, focus_policy_id=999)

    assert len(result.policies) == POLICY_SEARCH_PAGE_LIMIT
    assert result.policies[0] is requested
    assert result.total == 250
    assert service.calls[-1] == ("get", 999)


def test_resolve_active_policy_uses_selection_id():
    first = _policy(1, "RECENT-1", "Recent Insured")
    second = _policy(2, "RECENT-2", "Other Insured")
    service = _FakePolicyService([first, second], 2)
    result = BoundedPolicySearchResult(policies=[first, second], total=2, term=None)

    active = resolve_active_policy(
        service,
        PolicySearchSelection(policy_id=2),
        result,
    )

    assert active == ActivePolicyResult(policy=second, error=None)


def test_resolve_active_policy_uses_focus_policy_id_for_deep_link():
    first = _policy(1, "RECENT-1", "Recent Insured")
    requested = _policy(999, "ARCHIVE-999", "Archived Insured")
    service = _FakePolicyService([first, requested], 2, by_id={999: requested})
    result = BoundedPolicySearchResult(policies=[requested, first], total=2, term=None)

    active = resolve_active_policy(
        service,
        PolicySearchSelection(),
        result,
        focus_policy_id=999,
    )

    assert active == ActivePolicyResult(policy=requested, error=None)


def test_resolve_active_policy_requires_pick_when_multiple_match():
    first = _policy(1, "RECENT-1", "Recent Insured")
    second = _policy(2, "RECENT-2", "Other Insured")
    service = _FakePolicyService([first, second], 2)
    result = BoundedPolicySearchResult(policies=[first, second], total=2, term="RECENT")

    active = resolve_active_policy(
        service,
        PolicySearchSelection(term="RECENT"),
        result,
    )

    assert active.policy is None
    assert "Pick one" in (active.error or "")


def test_resolve_active_policy_does_not_default_to_first_recent():
    first = _policy(1, "RECENT-1", "Recent Insured")
    second = _policy(2, "RECENT-2", "Other Insured")
    service = _FakePolicyService([first, second], 2)
    result = BoundedPolicySearchResult(policies=[first, second], total=2, term=None)

    active = resolve_active_policy(
        service,
        PolicySearchSelection(),
        result,
    )

    assert active.policy is None
    assert "Search and select" in (active.error or "")


def test_resolve_active_policy_auto_picks_single_search_match():
    match = _policy(1, "MATCH-1", "Matched Insured")
    service = _FakePolicyService([match], 1)
    result = BoundedPolicySearchResult(policies=[match], total=1, term="MATCH")

    active = resolve_active_policy(
        service,
        PolicySearchSelection(term="MATCH"),
        result,
    )

    assert active == ActivePolicyResult(policy=match, error=None)
