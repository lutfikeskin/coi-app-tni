"""Shared policy search selectbox (Database + Create COI)."""

# Streamlit UI (pre-HTMX-migration) — new UI work goes in web/presenters +
# web/templates; do not extend this module.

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
    """Use policy numbers as option values so typed numbers match existing options."""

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


def _load_policy_select_options(
    service: PolicyQueryPort,
    *,
    focus_policy_id: int | None = None,
) -> tuple[list[str], dict[str, Any], dict[int, Any]]:
    policies = list(
        service.search_policies(None, limit=POLICY_SEARCH_PAGE_LIMIT, eager=False)
    )
    if focus_policy_id is not None:
        focus = service.get_policy_by_id(focus_policy_id)
        if focus is not None and not any(policy.id == focus.id for policy in policies):
            policies = [focus] + [
                policy for policy in policies if policy.id != focus.id
            ][: POLICY_SEARCH_PAGE_LIMIT - 1]
    if not policies:
        return [], {}, {}
    return _build_policy_option_maps(policies)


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
) -> PolicySearchSelection:
    if selected is None:
        return PolicySearchSelection()

    policy = policies_by_option.get(selected)
    if policy is None and isinstance(selected, str):
        disambiguated_id = _parse_disambiguated_policy_id(selected)
        if disambiguated_id is not None:
            policy = policies_by_id.get(disambiguated_id)
    if policy is not None:
        term = (policy.policy_number or policy.insured_name or "").strip() or None
        return PolicySearchSelection(term=term, policy_id=policy.id)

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


def init_policy_search_widget_state(
    *,
    key: str,
    session_state,
    service: PolicyQueryPort,
    default_policy_id: int | None,
    focus_policy_id: int | None = None,
) -> None:
    """Seed the combobox once so users can select, edit, and paste the default value."""
    if key in session_state or default_policy_id is None:
        return
    option_values, policies_by_option, policies_by_id = _load_policy_select_options(
        service,
        focus_policy_id=focus_policy_id or default_policy_id,
    )
    if not option_values:
        return
    default_query = option_value_for_policy_id(
        service,
        policies_by_option,
        policies_by_id,
        default_policy_id,
    )
    if default_query:
        session_state[key] = default_query


def render_policy_search_selectbox(
    service: PolicyQueryPort,
    *,
    key: str,
    focus_policy_id: int | None = None,
) -> PolicySearchSelection:
    """Native Streamlit selectbox with type-to-filter dropdown and free-text search."""
    option_values, policies_by_option, policies_by_id = _load_policy_select_options(
        service,
        focus_policy_id=focus_policy_id,
    )

    if not option_values:
        st.selectbox(
            _POLICY_SEARCH_LABEL,
            options=[],
            index=None,
            placeholder="No policies in the database yet",
            disabled=True,
            key=key,
            help=_POLICY_SEARCH_HELP,
        )
        return PolicySearchSelection()

    selected = st.selectbox(
        _POLICY_SEARCH_LABEL,
        options=option_values,
        index=None,
        format_func=lambda option: _policy_suggestion_label(policies_by_option[option]),
        placeholder=_POLICY_SEARCH_PLACEHOLDER,
        accept_new_options=True,
        filter_mode="contains",
        key=key,
        help=_POLICY_SEARCH_HELP,
    )
    return resolve_policy_search_selection(
        service,
        selected,
        policies_by_option,
        policies_by_id,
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
