"""Shared Insured Details form used by Create COI, No Loss, and Cancellation."""

from __future__ import annotations

import streamlit as st

from utils.naic_utils import resolve_naic_number
from views.coi.form_state import InsuredFormState


def insured_widget_keys(policy_id: int, *, prefix: str = "coi_insured") -> dict[str, str]:
    return {
        "name": f"{prefix}_name_{policy_id}",
        "addr": f"{prefix}_addr_{policy_id}",
        "city": f"{prefix}_city_{policy_id}",
        "state": f"{prefix}_state_{policy_id}",
        "zip": f"{prefix}_zip_{policy_id}",
        "naic": f"{prefix}_naic_{policy_id}",
        "insurer": f"{prefix}_insurer_{policy_id}",
    }


def insured_default_values(p, base_p_data: dict, keys: dict[str, str]) -> dict[str, str]:
    return {
        keys["name"]: p.insured_name or "",
        keys["addr"]: p.insured_address or "",
        keys["city"]: p.insured_city or "",
        keys["state"]: p.insured_state_code or "",
        keys["zip"]: p.insured_zip or "",
        keys["naic"]: resolve_naic_number(
            explicit_naic=p.naic_number,
            carrier_name=p.carrier_name,
            underwriter_name=getattr(p, "underwriter_name", None),
        )
        or "",
        keys["insurer"]: base_p_data.get("carrier_name") or "",
    }


def ensure_insured_widgets(p, base_p_data: dict, keys: dict[str, str]) -> None:
    for widget_key, default_value in insured_default_values(p, base_p_data, keys).items():
        if widget_key not in st.session_state:
            st.session_state[widget_key] = default_value


def apply_insured_defaults(p, base_p_data: dict, keys: dict[str, str]) -> None:
    for widget_key, default_value in insured_default_values(p, base_p_data, keys).items():
        st.session_state[widget_key] = default_value


def policy_reset_button(*, key: str, help_text: str = "Reset from policy") -> bool:
    return st.button(
        "",
        key=key,
        help=help_text,
        type="tertiary",
        icon=":material/restore:",
        use_container_width=False,
    )


def render_section_heading(
    title: str,
    *,
    reset_key: str | None = None,
    use_subheader: bool = True,
) -> bool:
    if not reset_key:
        if use_subheader:
            st.subheader(title)
        else:
            st.markdown(f"**{title}**")
        return False

    title_col, reset_col = st.columns([1, 0.04], gap="small", vertical_alignment="center")
    with title_col:
        if use_subheader:
            st.subheader(title)
        else:
            st.markdown(f"**{title}**")
    with reset_col:
        return policy_reset_button(key=reset_key)
    return False


def read_insured_form_state(keys: dict[str, str]) -> InsuredFormState:
    return InsuredFormState(
        i_name=st.session_state.get(keys["name"], ""),
        i_addr=st.session_state.get(keys["addr"], ""),
        i_city=st.session_state.get(keys["city"], ""),
        i_state=st.session_state.get(keys["state"], ""),
        i_zip=st.session_state.get(keys["zip"], ""),
        i_naic=st.session_state.get(keys["naic"], ""),
        i_insurer_name=st.session_state.get(keys["insurer"], ""),
    )


def render_insured_fields(keys: dict[str, str]) -> None:
    ic1, ic2 = st.columns(2)
    with ic1:
        st.text_input("Insured Name", key=keys["name"])
        st.text_input("Insured Address", key=keys["addr"])
        st.text_input("Insured City", key=keys["city"])
    with ic2:
        st.text_input("Insured State", key=keys["state"])
        st.text_input("Insured Zip", key=keys["zip"])
        st.text_input("Insurer NAIC #", key=keys["naic"])
        st.text_input(
            "Insurer Legal Name",
            key=keys["insurer"],
            help="Uses underwriter/legal entity when available; carrier brand remains searchable in the database.",
        )


def render_insured_section(
    p,
    base_p_data: dict,
    *,
    prefix: str = "coi_insured",
    reset_key: str | None = None,
) -> InsuredFormState:
    keys = insured_widget_keys(p.id, prefix=prefix)
    ensure_insured_widgets(p, base_p_data, keys)
    heading_reset_key = reset_key or f"reset_insured_{prefix}_{p.id}"
    if render_section_heading("Insured Details", reset_key=heading_reset_key):
        apply_insured_defaults(p, base_p_data, keys)
        st.rerun()
    render_insured_fields(keys)
    return read_insured_form_state(keys)
