"""Shared policy search UI (Database + Create COI / document pickers)."""

from __future__ import annotations

from collections import Counter
from typing import Any

import streamlit as st

from core.application.protocols import PolicyQueryPort
from core.constants import POLICY_SEARCH_PAGE_LIMIT
from core.policy_search import PolicySearchSelection

_POLICY_SEARCH_LABEL = "Search by Policy #, Insured, VIN, or Additional Interest"
_POLICY_SEARCH_PLACEHOLDER = "Type a policy number, insured, VIN, interest name, or type…"
_POLICY_SEARCH_HELP = (
    "Searches the full policy database by policy number, insured name, vehicle VIN, "
    "or Additional Interest name/type. Leave empty to show the "
    f"{POLICY_SEARCH_PAGE_LIMIT} most recently modified policies."
)
_POLICY_PICK_LABEL = "Matching policies"


def _policy_suggestion_label(policy) -> str:
    number = (policy.policy_number or "").strip() or "No policy #"
    insured = (policy.insured_name or "Unknown insured").strip()
    carrier = (policy.carrier_name or "").strip()
    if carrier:
        return f"{number} · {insured} · {carrier}"
    return f"{number} · {insured}"


def _policy_number_counts(policies: list[Any]) -> Counter[str]:
    counts: Counter[str] = Counter()
    for policy in policies:
        number = (policy.policy_number or "").strip()
        if number:
            counts[number] += 1
    return counts


def policy_option_value(policy, number_counts: Counter[str]) -> str:
    """Stable select option value; disambiguate duplicate policy numbers by id."""
    number = (policy.policy_number or "").strip()
    if number and number_counts.get(number, 0) == 1:
        return number
    if number:
        return f"{number} · id {policy.id}"
    return f"id:{policy.id}"


def _build_policy_option_maps(
    policies: list[Any],
) -> tuple[list[str], dict[str, Any], dict[int, Any]]:
    number_counts = _policy_number_counts(policies)
    options: list[str] = []
    policies_by_option: dict[str, Any] = {}
    policies_by_id: dict[int, Any] = {}
    for policy in policies:
        option = policy_option_value(policy, number_counts)
        options.append(option)
        policies_by_option[option] = policy
        policies_by_id[policy.id] = policy
    return options, policies_by_option, policies_by_id


def _parse_disambiguated_policy_id(option: str) -> int | None:
    marker = " · id "
    if marker not in option:
        return None
    suffix = option.rsplit(marker, 1)[-1].strip()
    try:
        return int(suffix)
    except ValueError:
        return None


def resolve_policy_search_selection(
    service: PolicyQueryPort,
    selected: object | None,
    policies_by_option: dict[str, Any],
    policies_by_id: dict[int, Any],
    *,
    term: str | None = None,
) -> PolicySearchSelection:
    """Map a picker selection to term + optional policy id.

    ``term`` is the text-box query (drives Database table / server search).
    When a match is picked, ``policy_id`` is set; the search term is preserved.
    """
    cleaned_term = term.strip() if isinstance(term, str) and term.strip() else None

    if selected is None:
        return PolicySearchSelection(term=cleaned_term, policy_id=None)

    policy = policies_by_option.get(selected)
    if policy is None and isinstance(selected, str):
        disambiguated_id = _parse_disambiguated_policy_id(selected)
        if disambiguated_id is not None:
            policy = policies_by_id.get(disambiguated_id)
            if policy is None:
                policy = service.get_policy_by_id(disambiguated_id)
    if policy is not None:
        return PolicySearchSelection(term=cleaned_term, policy_id=policy.id)

    # Unknown picker value: treat as free text only if no explicit term was provided.
    if cleaned_term is not None:
        return PolicySearchSelection(term=cleaned_term, policy_id=None)
    cleaned = str(selected).strip()
    return PolicySearchSelection(term=cleaned or None, policy_id=None)


def option_value_for_policy_id(
    service: PolicyQueryPort,
    policies_by_option: dict[str, Any],
    policies_by_id: dict[int, Any],
    policy_id: int,
) -> str | None:
    """Return the selectbox option value for a policy id, if known."""
    policy = policies_by_id.get(policy_id) or service.get_policy_by_id(policy_id)
    if policy is None:
        return None
    for option, candidate in policies_by_option.items():
        if candidate.id == policy.id:
            return option
    number_counts = _policy_number_counts([policy])
    return policy_option_value(policy, number_counts)


def _query_key(key: str) -> str:
    return f"{key}_query"


def _pick_key(key: str) -> str:
    return f"{key}_pick"


def _last_query_key(key: str) -> str:
    return f"{key}_last_query"


def init_policy_search_widget_state(
    *,
    key: str,
    session_state,
    service: PolicyQueryPort,
    default_policy_id: int | None,
    focus_policy_id: int | None = None,
) -> None:
    """Seed the search text box once with the default policy number."""
    query_key = _query_key(key)
    if query_key in session_state or default_policy_id is None:
        return
    policy = service.get_policy_by_id(default_policy_id)
    if policy is None and focus_policy_id is not None:
        policy = service.get_policy_by_id(focus_policy_id)
    if policy is None:
        return
    number = (policy.policy_number or "").strip()
    if number:
        session_state[query_key] = number
    else:
        session_state[query_key] = f"id:{policy.id}"


def _load_search_matches(
    service: PolicyQueryPort,
    term: str | None,
    *,
    focus_policy_id: int | None = None,
) -> list[Any]:
    policies = list(
        service.search_policies(term, limit=POLICY_SEARCH_PAGE_LIMIT, eager=False)
    )
    if focus_policy_id is None:
        return policies
    focus = service.get_policy_by_id(focus_policy_id)
    if focus is None:
        return policies
    if any(policy.id == focus.id for policy in policies):
        return policies
    return [focus] + [policy for policy in policies if policy.id != focus.id][
        : POLICY_SEARCH_PAGE_LIMIT - 1
    ]


def render_policy_search_selectbox(
    service: PolicyQueryPort,
    *,
    key: str,
    focus_policy_id: int | None = None,
) -> PolicySearchSelection:
    """Text search against the full DB, then pick from matching policies.

    Typing updates server-side results (policy #, insured, VIN, Additional Interest).
    The match selectbox lists those results — not a static recent-only dropdown.
    """
    query_key = _query_key(key)
    pick_key = _pick_key(key)
    last_query_key = _last_query_key(key)

    term_raw = st.text_input(
        _POLICY_SEARCH_LABEL,
        placeholder=_POLICY_SEARCH_PLACEHOLDER,
        key=query_key,
        help=_POLICY_SEARCH_HELP,
    )
    term = term_raw.strip() or None

    # Reset the picker when the query changes so a stale id is not kept.
    if st.session_state.get(last_query_key) != term_raw:
        st.session_state[last_query_key] = term_raw
        st.session_state.pop(pick_key, None)

    policies = _load_search_matches(
        service,
        term,
        focus_policy_id=focus_policy_id,
    )
    if not policies:
        if term:
            st.caption("No matching policies.")
        else:
            st.caption("No policies in the database yet.")
        return PolicySearchSelection(term=term, policy_id=None)

    option_values, policies_by_option, policies_by_id = _build_policy_option_maps(
        policies
    )

    def _format(option: str) -> str:
        policy = policies_by_option.get(option)
        if policy is None:
            return str(option)
        return _policy_suggestion_label(policy)

    # Single match: default the picker so COI can resolve without an extra click.
    default_index = 0 if len(option_values) == 1 else None
    selected = st.selectbox(
        _POLICY_PICK_LABEL,
        options=option_values,
        index=default_index,
        format_func=_format,
        placeholder="Select a policy…",
        key=pick_key,
        help="Results from the search above (up to "
        f"{POLICY_SEARCH_PAGE_LIMIT}). Pick one for COI / document flows.",
    )
    return resolve_policy_search_selection(
        service,
        selected,
        policies_by_option,
        policies_by_id,
        term=term,
    )


def render_policy_search_captions(*, shown: int, total: int, term: str | None) -> None:
    if total > shown:
        label = "matching" if term else "recently modified"
        st.caption(
            f"Showing {shown} of {total} {label} policies. "
            "Refine your search to narrow the results."
        )
    elif term:
        st.caption(f"{shown} matching polic{'y' if shown == 1 else 'ies'}.")
    else:
        st.caption(f"Showing {shown} recently modified policies.")
