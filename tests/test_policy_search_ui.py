from collections import Counter
from types import SimpleNamespace

from core.policy_search import PolicySearchSelection
from views.policy_search_ui import (
    option_value_for_policy_id,
    policy_option_value,
    resolve_policy_search_selection,
)


class _FakePolicyService:
    def __init__(self, by_id=None):
        self.by_id = by_id or {}

    def get_policy_by_id(self, policy_id):
        return self.by_id.get(policy_id)


def _policy(policy_id, number, insured):
    return SimpleNamespace(
        id=policy_id,
        policy_number=number,
        insured_name=insured,
        carrier_name="GEICO",
    )


def test_policy_option_value_uses_unique_policy_number():
    policy = _policy(1, "9300323774", "Kibrom Gebremichael")
    counts = Counter({"9300323774": 1})

    assert policy_option_value(policy, counts) == "9300323774"


def test_policy_option_value_disambiguates_duplicate_numbers():
    first = _policy(1, "DUP-1", "First Insured")
    second = _policy(2, "DUP-1", "Second Insured")
    counts = Counter({"DUP-1": 2})

    assert policy_option_value(first, counts) == "DUP-1 · id 1"
    assert policy_option_value(second, counts) == "DUP-1 · id 2"


def test_resolve_policy_search_selection_matches_option_value():
    policy = _policy(1, "9300323774", "Kibrom Gebremichael")
    service = _FakePolicyService()
    policies_by_option = {"9300323774": policy}
    policies_by_id = {1: policy}

    selection = resolve_policy_search_selection(
        service,
        "9300323774",
        policies_by_option,
        policies_by_id,
    )

    assert selection == PolicySearchSelection(term="9300323774", policy_id=1)


def test_resolve_policy_search_selection_returns_free_text_term():
    service = _FakePolicyService()

    selection = resolve_policy_search_selection(service, "Kibro", {}, {})

    assert selection == PolicySearchSelection(term="Kibro", policy_id=None)


def test_resolve_policy_search_selection_parses_disambiguated_option():
    policy = _policy(2, "DUP-1", "Second Insured")
    service = _FakePolicyService()
    option = "DUP-1 · id 2"
    policies_by_option = {option: policy}
    policies_by_id = {2: policy}

    selection = resolve_policy_search_selection(
        service,
        option,
        policies_by_option,
        policies_by_id,
    )

    assert selection == PolicySearchSelection(term="DUP-1", policy_id=2)


def test_option_value_for_policy_id_uses_existing_option():
    policy = _policy(1, "9300323774", "Kibrom Gebremichael")
    service = _FakePolicyService(by_id={1: policy})
    policies_by_option = {"9300323774": policy}
    policies_by_id = {1: policy}

    assert (
        option_value_for_policy_id(
            service,
            policies_by_option,
            policies_by_id,
            1,
        )
        == "9300323774"
    )
