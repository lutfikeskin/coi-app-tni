from collections import Counter
from types import SimpleNamespace

from core.policy_search import PolicySearchSelection
from views.policy_search_ui import (
    option_value_for_policy_id,
    policy_option_value,
    resolve_policy_search_selection,
)


class _FakePolicyService:
    def __init__(self, by_id=None, search_results=None):
        self.by_id = by_id or {}
        self.search_results = search_results or []
        self.search_calls = []

    def get_policy_by_id(self, policy_id):
        return self.by_id.get(policy_id)

    def search_policies(self, term=None, limit=100, eager=False):
        self.search_calls.append({"term": term, "limit": limit, "eager": eager})
        return list(self.search_results)[:limit]


def _policy(policy_id, number, insured, carrier="GEICO"):
    return SimpleNamespace(
        id=policy_id,
        policy_number=number,
        insured_name=insured,
        carrier_name=carrier,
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


def test_resolve_policy_search_selection_keeps_query_term_when_picking():
    policy = _policy(1, "9300323774", "Kibrom Gebremichael")
    service = _FakePolicyService()
    policies_by_option = {"9300323774": policy}
    policies_by_id = {1: policy}

    selection = resolve_policy_search_selection(
        service,
        "9300323774",
        policies_by_option,
        policies_by_id,
        term="Delta Express",
    )

    assert selection == PolicySearchSelection(term="Delta Express", policy_id=1)


def test_resolve_policy_search_selection_returns_query_term_without_pick():
    service = _FakePolicyService()

    selection = resolve_policy_search_selection(
        service,
        None,
        {},
        {},
        term="Kibro",
    )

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
        term="DUP",
    )

    assert selection == PolicySearchSelection(term="DUP", policy_id=2)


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


def test_init_policy_search_widget_state_seeds_query_box():
    from views.policy_search_ui import init_policy_search_widget_state

    policy = _policy(7, "POL-7", "Ada Trucking")
    service = _FakePolicyService(by_id={7: policy})
    session_state = {}

    init_policy_search_widget_state(
        key="coi_policy_search",
        session_state=session_state,
        service=service,
        default_policy_id=7,
    )

    assert session_state["coi_policy_search_query"] == "POL-7"
    # Second call must not overwrite user edits.
    session_state["coi_policy_search_query"] = "user typed"
    init_policy_search_widget_state(
        key="coi_policy_search",
        session_state=session_state,
        service=service,
        default_policy_id=7,
    )
    assert session_state["coi_policy_search_query"] == "user typed"


def test_render_policy_search_selectbox_searches_server_on_typed_term():
    from streamlit.testing.v1 import AppTest

    # Script imports the real UI and injects a fake service via session.
    at = AppTest.from_string(
        """
from types import SimpleNamespace
import streamlit as st
from views.policy_search_ui import render_policy_search_selectbox

class FakeService:
    def __init__(self):
        self.calls = []
        self.by_id = {}

    def search_policies(self, term=None, limit=100, eager=False):
        self.calls.append(term)
        st.session_state["_search_calls"] = list(self.calls)
        if term and "DELTA" in str(term).upper():
            return [
                SimpleNamespace(
                    id=11,
                    policy_number="AI-1",
                    insured_name="Ada",
                    carrier_name="GEICO",
                ),
                SimpleNamespace(
                    id=12,
                    policy_number="AI-2",
                    insured_name="Bea",
                    carrier_name="Progressive",
                ),
            ]
        return [
            SimpleNamespace(
                id=1,
                policy_number="RECENT-1",
                insured_name="Recent",
                carrier_name="GEICO",
            )
        ]

    def get_policy_by_id(self, policy_id):
        return None

service = FakeService()
selection = render_policy_search_selectbox(service, key="db_policy_search")
st.session_state["_selection_term"] = selection.term
st.session_state["_selection_policy_id"] = selection.policy_id
""",
        default_timeout=10,
    )
    at.run()
    assert not at.exception
    # Empty query still hits server with None (recent list).
    assert at.session_state["_search_calls"][-1] is None

    at.text_input[0].set_value("Delta Express").run()
    assert not at.exception
    assert at.session_state["_search_calls"][-1] == "Delta Express"
    assert at.session_state["_selection_term"] == "Delta Express"
    # Multiple matches: no auto-pick until the user selects one.
    assert at.session_state["_selection_policy_id"] is None
    assert len(at.selectbox[0].options) == 2
