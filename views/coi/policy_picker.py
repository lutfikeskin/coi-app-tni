"""COI policy search and selection orchestration."""

# Streamlit UI (pre-HTMX-migration) — new UI work goes in web/presenters +
# web/templates; do not extend this module.

from __future__ import annotations

from dataclasses import dataclass

from collections.abc import Callable

import streamlit as st

from core.application.protocols import PolicyQueryPort
from core.constants import POLICY_SEARCH_PAGE_LIMIT
from core.database import Policy
from core.policy_search import (
    bounded_policy_search,
    resolve_active_policy,
)
from views.policy_search_ui import (
    init_policy_search_widget_state,
    render_policy_search_selectbox,
)

_COI_POLICY_SEARCH_KEY = "coi_policy_search"


@dataclass(frozen=True)
class CoiPolicyPickerResult:
    policy: Policy
    term: str | None
    policies: list[Policy]
    total: int
    bulk_mode: bool = False


def _parse_deep_link_policy_id(session_state) -> int | None:
    raw_coi_id = session_state.pop("coi_policy_id", None)
    try:
        return int(raw_coi_id) if raw_coi_id is not None else None
    except (TypeError, ValueError):
        return None


def _default_focus_policy_id(service: PolicyQueryPort, session_state) -> int | None:
    recent = service.search_policies(None, limit=1)
    if not recent:
        return None
    return recent[0].id


def render_coi_policy_picker(
    service: PolicyQueryPort,
    session_state,
    *,
    mode_toggle: Callable[[], bool] | None = None,
) -> CoiPolicyPickerResult | None:
    """Render search UI and resolve the active COI policy."""

    focus_policy_id = _parse_deep_link_policy_id(session_state)

    default_policy_id = focus_policy_id
    if default_policy_id is None and _COI_POLICY_SEARCH_KEY not in session_state:
        default_policy_id = _default_focus_policy_id(service, session_state)

    init_policy_search_widget_state(
        key=_COI_POLICY_SEARCH_KEY,
        session_state=session_state,
        service=service,
        default_policy_id=default_policy_id,
        focus_policy_id=focus_policy_id,
    )

    bulk_mode = False
    if mode_toggle is not None:
        col_search, col_mode = st.columns([4, 1], vertical_alignment="bottom")
        with col_mode:
            bulk_mode = mode_toggle()
        with col_search:
            selection = render_policy_search_selectbox(
                service,
                key=_COI_POLICY_SEARCH_KEY,
                focus_policy_id=focus_policy_id,
            )
    else:
        selection = render_policy_search_selectbox(
            service,
            key=_COI_POLICY_SEARCH_KEY,
            focus_policy_id=focus_policy_id,
        )
    term = selection.term

    search_focus_id = focus_policy_id
    if search_focus_id is None:
        search_focus_id = selection.policy_id

    result = bounded_policy_search(
        service,
        term,
        focus_policy_id=search_focus_id,
        limit=POLICY_SEARCH_PAGE_LIMIT,
    )
    if not result.policies:
        if term:
            st.info(
                "No policies match this search. Try a policy number, insured name, VIN, "
                "or Additional Interest."
            )
        else:
            st.warning("No policies in the database yet.")
        return None

    active = resolve_active_policy(
        service,
        selection,
        result,
        focus_policy_id=focus_policy_id,
    )
    if active.error:
        st.info(active.error)
        return None
    if active.policy is None:
        st.info("Search and select a policy above to create a COI.")
        return None

    return CoiPolicyPickerResult(
        policy=active.policy,
        term=term,
        policies=result.policies,
        total=result.total,
        bulk_mode=bulk_mode,
    )
