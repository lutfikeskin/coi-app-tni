"""Certificate holder UI for the Create COI page."""

# Streamlit UI (pre-HTMX-migration) — new UI work goes in web/presenters +
# web/templates; do not extend this module.

from __future__ import annotations

import re
from typing import Any

import streamlit as st

from core.application.coi_delivery import validate_recipients
from core.database import get_session
from modules.coi.holders import COIHolderError
from views.coi.form_state import COI_TYPE_OPTIONS, LIENHOLDER_HOLDER_PLACEHOLDER, HolderFormState
from views.coi.page_context import CreateCOPageContext


def _apply_holder_to_session(holder: dict) -> None:
    st.session_state["h_name"] = holder.get("name", "")
    st.session_state["h_addr"] = holder.get("address", "")
    st.session_state["h_city"] = holder.get("city", "")
    st.session_state["h_state"] = holder.get("state", "")
    st.session_state["h_zip"] = holder.get("zip", "")
    raw_email = holder.get("email", "")
    parsed_email = validate_recipients(raw_email)
    st.session_state["h_email"] = (
        parsed_email.normalized
        if not parsed_email.invalid_tokens
        else re.sub(r"[\r\n;/]+", ",", str(raw_email or ""))
    )


def _ensure_coi_companies_loaded(ctx: CreateCOPageContext) -> None:
    if "coi_companies" in st.session_state:
        return
    session = get_session(st.session_state.db_engine)
    try:
        st.session_state.coi_companies = ctx.services.backup(session).load_holder_library()
    except COIHolderError as exc:
        st.session_state.coi_companies = {}
        st.error(f"Could not load COI holder library: {exc}")
    except Exception as exc:
        st.session_state.coi_companies = {}
        st.error(f"Could not load COI holder library: {exc}")
    finally:
        session.close()


def _render_add_holder_form(ctx: CreateCOPageContext) -> None:
    with st.form("add_coi_holder", clear_on_submit=True):
        new_name = st.text_input("Holder Name *")
        new_addr = st.text_input("Address")
        nc1, nc2 = st.columns(2)
        with nc1:
            new_city = st.text_input("City")
            new_state = st.text_input("State")
        with nc2:
            new_zip = st.text_input("Zip")
            new_email = st.text_input("Email (optional)")
        save_holder = st.form_submit_button("Save to holder library", type="primary")
    if save_holder:
        try:
            parsed_email = validate_recipients(new_email)
            if parsed_email.invalid_tokens:
                raise ValueError(
                    "Invalid recipient address: " + ", ".join(parsed_email.invalid_tokens)
                )
            session = get_session(st.session_state.db_engine)
            try:
                service = ctx.services.backup(session)
                saved = service.append_holder(
                    name=new_name,
                    address=new_addr,
                    city=new_city,
                    state=new_state,
                    zip_code=new_zip,
                    email=parsed_email.normalized,
                )
                st.session_state.coi_companies = service.load_holder_library()
            finally:
                session.close()
            st.session_state["selected_coi_company"] = saved["name"]
            _apply_holder_to_session(saved)
            st.success(f"Saved '{saved['name']}' to holder library.")
            st.rerun()
        except (COIHolderError, ValueError) as exc:
            st.error(str(exc))
        except Exception as exc:
            st.error(f"Could not save holder: {exc}")


def _render_add_holder_popover(
    *,
    ctx: CreateCOPageContext,
    button_key: str,
) -> None:
    with st.popover("Add new holder", use_container_width=True, key=button_key):
        _render_add_holder_form(ctx)


def _format_vehicle_option(v) -> str:
    """Render a vehicle for the Lienholder multiselect: 'Year Make Model - VIN'."""

    parts = [str(v.year or "").strip(), (v.make or "").strip(), (v.model or "").strip()]
    head = " ".join(p for p in parts if p) or "Vehicle"
    return f"{head} - {v.vin or 'no VIN'}"


def _render_holder_section(
    *,
    ctx: CreateCOPageContext,
    p,
    coi_workflow,
    bulk_mode: bool,
) -> HolderFormState:
    st.subheader("Certificate Holder Details")
    coi_type_key = f"coi_type_{p.id}"
    coi_type = st.radio(
        "COI Type",
        options=COI_TYPE_OPTIONS,
        horizontal=True,
        key=coi_type_key,
        help=(
            "Additional Insured: standard COI. "
            "Certificate Holder: drops the 'also listed as additional insured' clause and clears the ADDL INSD column. "
            "Lienholder: pick covered vehicles and replace Cargo with Comp/Coll deductibles."
        ),
    )

    selected_vehicle_objs: list[Any] = []
    if coi_type == "Lienholder":
        policy_vehicles = list(p.vehicles or [])
        if not policy_vehicles:
            st.warning("This policy has no vehicles to list as Loss Payee items.")
        veh_options = {_format_vehicle_option(v): v for v in policy_vehicles}
        selected_labels = st.multiselect(
            "Vehicles covered by Loss Payee clause",
            options=list(veh_options.keys()),
            key=f"coi_lien_vehicles_{p.id}",
        )
        selected_vehicle_objs = [veh_options[lbl] for lbl in selected_labels if lbl in veh_options]

    _ensure_coi_companies_loaded(ctx)
    company_options = sorted(list(st.session_state.coi_companies.keys()))

    if not bulk_mode:
        company_options_single = ["None"] + company_options

        def on_company_select():
            selected = st.session_state.get("selected_coi_company")
            if selected and selected != "None":
                comp_data = st.session_state.coi_companies.get(selected, {})
                _apply_holder_to_session(comp_data)

        holder_top_l, holder_top_r = st.columns([65, 45], vertical_alignment="bottom")
        with holder_top_l:
            st.selectbox(
                "Quick fill from holder library",
                options=company_options_single,
                key="selected_coi_company",
                on_change=on_company_select,
            )
        with holder_top_r:
            _render_add_holder_popover(ctx=ctx, button_key="add_coi_holder_single")

        for key, default in (
            ("h_name", ""),
            ("h_addr", ""),
            ("h_city", ""),
            ("h_state", ""),
            ("h_zip", ""),
            ("h_email", ""),
        ):
            if key not in st.session_state:
                st.session_state[key] = default

        c1, c2 = st.columns(2)
        with c1:
            h_name = st.text_input("Holder Name", key="h_name")
            h_addr = st.text_input("Address", key="h_addr")
            h_city = st.text_input("City", key="h_city")
        with c2:
            h_state = st.text_input("State", key="h_state")
            h_zip = st.text_input("Zip", key="h_zip")
            h_email = st.text_input("Email (for Gmail draft)", key="h_email")

        return HolderFormState(
            coi_type=coi_type,
            selected_vehicle_objs=selected_vehicle_objs,
            h_name=h_name,
            h_addr=h_addr,
            h_city=h_city,
            h_state=h_state,
            h_zip=h_zip,
            h_email=h_email,
        )

    bulk_top_l, bulk_top_r = st.columns([65, 45], vertical_alignment="bottom")
    with bulk_top_l:
        selected_companies = st.multiselect("Select Companies", options=company_options)
    with bulk_top_r:
        _render_add_holder_popover(ctx=ctx, button_key="add_coi_holder_bulk")

    if coi_type == "Lienholder":
        st.caption(
            f"Bulk Lienholder COIs replace `{LIENHOLDER_HOLDER_PLACEHOLDER}` "
            "with each company's name when generating."
        )

    if selected_companies:
        st.info(f"Selected {len(selected_companies)} companies for bulk generation.")

    return HolderFormState(
        coi_type=coi_type,
        selected_vehicle_objs=selected_vehicle_objs,
        selected_companies=selected_companies,
    )
