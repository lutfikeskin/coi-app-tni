from types import SimpleNamespace

from core.constants import POLICY_SEARCH_PAGE_LIMIT
from views.create_coi import _policy_selector_config, _search_coi_policies


class _FakePolicyService:
    def __init__(self, results, total, by_id=None):
        self.results = results
        self.total = total
        self.by_id = by_id or {}
        self.calls = []

    def search_policies(self, term, *, limit):
        self.calls.append(("search", term, limit))
        return list(self.results)

    def count_policies(self, term):
        self.calls.append(("count", term))
        return self.total

    def get_policy_by_id(self, policy_id):
        self.calls.append(("get", policy_id))
        return self.by_id.get(policy_id)


def _policy(policy_id, number, insured):
    return SimpleNamespace(id=policy_id, policy_number=number, insured_name=insured)


def test_coi_search_passes_term_to_bounded_database_query():
    match = _policy(1, "MATCH-1", "Matched Insured")
    service = _FakePolicyService([match], 1)

    policies, total, selected = _search_coi_policies(service, "MATCH")

    assert policies == [match]
    assert total == 1
    assert selected is None
    assert service.calls[:2] == [
        ("search", "MATCH", POLICY_SEARCH_PAGE_LIMIT),
        ("count", "MATCH"),
    ]


def test_coi_search_injects_and_selects_deep_link_outside_results():
    recent = [_policy(i, f"RECENT-{i}", f"Insured {i}") for i in range(1, 101)]
    requested = _policy(999, "ARCHIVE-999", "Archived Insured")
    service = _FakePolicyService(recent, 250, by_id={999: requested})

    policies, total, selected = _search_coi_policies(service, None, 999)

    assert len(policies) == POLICY_SEARCH_PAGE_LIMIT
    assert policies[0] is requested
    assert total == 250
    assert selected == "ARCHIVE-999 - Archived Insured"


def test_policy_selector_changes_widget_key_when_results_change():
    old_options = {
        "OLD-1 - Previous Insured": _policy(1, "OLD-1", "Previous Insured")
    }
    matched_options = {
        "GOLD-1 - Gold Wing Trucking": _policy(2, "GOLD-1", "Gold Wing Trucking")
    }

    old_key, old_index = _policy_selector_config(old_options)
    matched_key, matched_index = _policy_selector_config(matched_options)

    assert old_key != matched_key
    assert old_index == 0
    assert matched_index == 0


def test_policy_selector_honors_deep_link_preference():
    first = _policy(1, "RECENT-1", "Recent Insured")
    requested = _policy(999, "ARCHIVE-999", "Archived Insured")
    options = {
        "RECENT-1 - Recent Insured": first,
        "ARCHIVE-999 - Archived Insured": requested,
    }

    _, selected_index = _policy_selector_config(
        options,
        "ARCHIVE-999 - Archived Insured",
    )

    assert selected_index == 1
