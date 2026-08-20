import streamlit as st
import pandas as pd
from datetime import date
from core.audit import current_audit_actor
from core.application.policy_lifecycle import (
    policy_status_display,
    resolve_policy_status,
)
from core.application.policy_service_support import compute_completeness_score
from core.database import Customer, CustomerEntity, Policy
from core.insured_entity import is_organization_name
from core.policy_limits import format_policy_limits, resolve_policy_limits, numeric_limit_amount
from views.edit_dialog import edit_policy_dialog
from core.policy_search import bounded_policy_search
from views.database_reports_ui import render_database_reports_menu
from views.policy_search_ui import (
    render_policy_search_captions,
    render_policy_search_selectbox,
)
from core.constants import POLICY_SEARCH_PAGE_LIMIT, POLICY_DELETE_CANDIDATE_LIMIT


CUSTOMER_PAGE_SIZE = 25
RELATIONSHIP_DISPLAY = {
    "renewal": ("🔄", "Possible Renewal"),
    "canceled_replaced": ("📋", "Possible Replacement"),
    "rewrite": ("✏️", "Possible Rewrite"),
    "same_customer_new_policy": ("👤", "Same Customer, New Policy"),
}


def _carrier_display(carrier_name: str | None, underwriter_name: str | None) -> str:
    carrier = (carrier_name or "").strip()
    underwriter = (underwriter_name or "").strip()
    if underwriter and carrier and underwriter.lower() != carrier.lower():
        return f"{carrier} ({underwriter})"
    return carrier or underwriter or "Unknown Carrier"


def _build_policy_table_rows(
    policies,
    completeness_score,
    *,
    search_term: str | None = None,
    today: date | None = None,
) -> list[dict]:
    """Build table rows for the Database policy records view."""
    data_list: list[dict] = []
    normalized_term = (search_term or "").strip().casefold()

    for p in policies:
        matched_interests: list[tuple[str, str]] = []
        seen_interests: set[tuple[str, str]] = set()
        if normalized_term:
            for interest in p.additional_interests:
                name = (interest.name or "").strip()
                interest_type = (interest.interest_type or "").strip()
                if normalized_term not in name.casefold() and normalized_term not in interest_type.casefold():
                    continue
                signature = (name.casefold(), interest_type.casefold())
                if signature not in seen_interests:
                    seen_interests.add(signature)
                    matched_interests.append((name, interest_type))

        limit_view = resolve_policy_limits(p)
        limit_display = format_policy_limits(limit_view)
        completeness = completeness_score(
            {
                "carrier_name": p.carrier_name,
                "underwriter_name": p.underwriter_name,
                "policy_number": p.policy_number,
                "effective_date": str(p.effective_date) if p.effective_date else None,
                "expiration_date": str(p.expiration_date) if p.expiration_date else None,
                "insured_name": p.insured_name,
                "liability_limit": limit_display["liability_limit"],
                "naic_number": p.naic_number,
                "insured_address": p.insured_address,
                "cargo_limit": limit_display["cargo_limit"],
            },
            p.document_type,
        )
        eligibility_status = "✅ Eligible"
        eligibility_text = "Eligible"
        liab_val = numeric_limit_amount(limit_view.auto_liability)
        cargo_val = numeric_limit_amount(limit_view.cargo)
        if liab_val < 1000000 or cargo_val < 100000:
            eligibility_status = "⚠️ Not Eligible"
            eligibility_text = "Not eligible"

        v_types = [v.vehicle_type for v in p.vehicles if v.vehicle_type]
        v_types_unique = sorted(list(set(v_types)))
        v_types_str = ", ".join(v_types_unique) if v_types_unique else "N/A"

        status_raw, status_display, status_text = policy_status_display(
            p,
            today=today,
        )
        if status_raw != "active":
            status_text = f"Non-active ({status_text})"

        data_list.append({
            "ID": p.id,
            "Status": status_display,
            "StatusText": status_text,
            "Policy#": p.policy_number,
            "Carrier": _carrier_display(p.carrier_name, p.underwriter_name),
            "Underwriter": p.underwriter_name,
            "NAIC": p.naic_number,
            "Insured": p.insured_name,
            "Additional Interest": "; ".join(name for name, _ in matched_interests),
            "Interest Type": "; ".join(interest_type for _, interest_type in matched_interests),
            "Business Name": p.business_name,
            "Address": p.insured_address,
            "City": p.insured_city,
            "State": p.insured_state_code,
            "Zip": p.insured_zip,
            "Vehicles": len(p.vehicles),
            "Vehicle Types": v_types_str,
            "Drivers": len(p.drivers),
            "Effective": p.effective_date.strftime("%Y-%m-%d") if p.effective_date else "N/A",
            "Expiration": p.expiration_date.strftime("%Y-%m-%d") if p.expiration_date else "N/A",
            "Premium": p.premium,
            "Auto Liability": limit_display["liability_limit"] or "N/A",
            "Cargo": limit_display["cargo_limit"] or "N/A",
            "Cargo Ded": limit_display["cargo_deductible"] or "N/A",
            "GL Limit": limit_display["general_liability_limit"] or "N/A",
            "UM/UIM": limit_display["um_uim_limit"] or "N/A",
            "Med Pay": limit_display["med_pay_limit"] or "N/A",
            "Comp Ded": limit_display["comp_deductible"] or "N/A",
            "Coll Ded": limit_display["coll_deductible"] or "N/A",
            "Has GL": "✅" if p.has_general_liability else "❌",
            "Comp/Coll": "✅" if p.has_full_collision else "❌",
            "Expedite": eligibility_status,
            "Eligibility": eligibility_text,
            "Type": p.policy_type,
            "Confidence": p.classification_confidence,
            "Completeness": f"{completeness['score']} ({'ready' if completeness['coi_ready'] else 'review'})",
            "Modified": p.updated_at.strftime("%Y-%m-%d %H:%M") if p.updated_at else "N/A",
        })

    return data_list


def _selected_table_row(df: pd.DataFrame, selected_indices) -> pd.Series | None:
    """Return the source row for a Streamlit dataframe single-row selection."""
    if not selected_indices:
        return None
    try:
        index = int(selected_indices[0])
    except (TypeError, ValueError):
        return None
    if index < 0 or index >= len(df):
        return None
    return df.iloc[index]


def _dataframe_selected_indices(grid_state) -> list[int]:
    """Read selected row indexes from st.dataframe(on_select=...) state."""
    if not grid_state:
        return []
    getter = getattr(grid_state, "get", None)
    grid_selection = getter("selection") if callable(getter) else None
    if not grid_selection:
        return []
    row_getter = getattr(grid_selection, "get", None)
    rows = row_getter("rows") if callable(row_getter) else None
    return list(rows or [])


def _customer_is_organization(customer) -> bool:
    party = getattr(customer, "party", None)
    if party and (party.party_type or "").lower() == "organization":
        return True
    return is_organization_name(customer.full_name)


def render_customer_row(customer, session, identity):
    policy_statuses = {
        p.id: resolve_policy_status(p)
        for p in customer.policies
    }
    active = [p for p in customer.policies if policy_statuses.get(p.id) == "active"]
    all_types = sorted(set(p.policy_type for p in customer.policies if p.policy_type))

    header = (
        f"**{customer.full_name}** — "
        f"{len(active)} active / "
        f"{len(customer.policies)} total"
    )
    if all_types:
        header += f" — {', '.join(all_types)}"

    with st.expander(header):
        account = getattr(customer, "account", None)
        party = getattr(customer, "party", None)
        if account:
            party_label = party.party_type if party else "unknown"
            st.caption(f"Account: {account.display_name} ({account.account_type}) · Party: {party_label}")

        if customer.entities:
            entity_strs = [
                f"`{e.entity_name}` ({e.entity_type})"
                for e in customer.entities
                if e.entity_name
            ]
            if entity_strs:
                st.markdown(f"**Known as:** {' · '.join(entity_strs)}")

        if getattr(customer, "needs_real_name_entry", False) and not _customer_is_organization(customer):
            st.warning(
                "⚠️ Customer was created from a commercial policy "
                "without a clear personal name. Please update."
            )
            new_name = st.text_input(
                "Enter the person's real name:",
                key=f"realname_{customer.id}",
            )
            if st.button("Update", key=f"updatename_{customer.id}") and new_name.strip():
                clean_name = new_name.strip()
                customer.full_name = clean_name
                customer.needs_real_name_entry = False
                identity.add_customer_entity(customer, clean_name, "personal")
                session.commit()
                st.rerun()

        st.divider()

        icons = {
            "active": "✅",
            "future": "🕒",
            "expired": "⏰",
            "canceled": "❌",
            "replaced": "🔄",
            "lapsed": "⚠️",
            "non_renewed": "⚠️",
        }
        labels = {"non_renewed": "Non-renewed"}
        for status in [
            "active",
            "future",
            "expired",
            "canceled",
            "replaced",
            "lapsed",
            "non_renewed",
        ]:
            status_pols = [
                p for p in customer.policies if policy_statuses.get(p.id) == status
            ]
            if not status_pols:
                continue
            status_label = labels.get(status, status.title())
            st.markdown(f"**{icons[status]} {status_label}**")
            for p in sorted(status_pols, key=lambda x: x.effective_date or date.min, reverse=True):
                c1, c2 = st.columns([3, 2])
                c1.markdown(
                    f"`{p.policy_number}` — {p.policy_type or 'unknown'} — "
                    f"{_carrier_display(p.carrier_name, getattr(p, 'underwriter_name', None))}"
                )
                c2.markdown(f"{p.effective_date} → {p.expiration_date}")

        has_business_entity = _customer_is_organization(customer) or any(
            (e.entity_type or "").lower() in {"business", "organization", "dba"}
            for e in (customer.entities or [])
            if e.entity_name
        )
        alias_label = "➕ Add alias / DBA" if has_business_entity else "➕ Add business name / DBA / alias"
        with st.expander(alias_label):
            new_entity = st.text_input("Entity name", key=f"newent_{customer.id}")
            new_type = st.selectbox(
                "Type",
                ["business", "dba", "maiden_name", "personal"],
                key=f"newent_type_{customer.id}",
            )
            if st.button("Add", key=f"addent_{customer.id}") and new_entity.strip():
                identity.add_customer_entity(
                    customer, new_entity.strip(), new_type, source="manual"
                )
                session.commit()
                st.rerun()


def render_customers_view(session, app_runtime):
    st.subheader("👥 Customer Portfolio")
    query = app_runtime.portfolio(
        session,
        actor=current_audit_actor(st.session_state),
    )
    col_search, col_filter = st.columns([3, 1])
    with col_search:
        search = st.text_input("🔍 Search by name or business", key="customer_search")
    with col_filter:
        customer_filter = st.selectbox(
            "Customer filter",
            ["Active customers", "All customers", "Orphans only"],
            key="customer_filter",
            help="Orphans are customer profiles with no remaining policies.",
        )
    search_lower = search.strip().lower()
    filter_map = {
        "Active customers": "active",
        "All customers": "all",
        "Orphans only": "orphans",
    }
    orphan_filter = filter_map[customer_filter]

    page_key = "customer_page_idx"
    if page_key not in st.session_state:
        st.session_state[page_key] = 0

    last_search_key = "customer_search_last"
    last_filter_key = "customer_filter_last"
    if (
        st.session_state.get(last_search_key) != search_lower
        or st.session_state.get(last_filter_key) != orphan_filter
    ):
        st.session_state[page_key] = 0
        st.session_state[last_search_key] = search_lower
        st.session_state[last_filter_key] = orphan_filter

    total_customers = query.count_customers(search_lower or None, orphan_filter=orphan_filter)
    customers = query.search_customers(
        search_lower or None,
        orphan_filter=orphan_filter,
        offset=st.session_state[page_key] * CUSTOMER_PAGE_SIZE,
        limit=CUSTOMER_PAGE_SIZE,
    )

    start = st.session_state[page_key] * CUSTOMER_PAGE_SIZE + 1 if total_customers else 0
    end = min((st.session_state[page_key] + 1) * CUSTOMER_PAGE_SIZE, total_customers)
    st.caption(f"Showing {start}-{end} of {total_customers} customer(s)")
    p1, p2, _ = st.columns([1, 1, 4])
    if p1.button("⬅️ Prev", disabled=st.session_state[page_key] == 0, key="customers_prev"):
        st.session_state[page_key] -= 1
        st.rerun()
    has_next = end < total_customers
    if p2.button("Next ➡️", disabled=not has_next, key="customers_next"):
        st.session_state[page_key] += 1
        st.rerun()

    if not customers:
        if orphan_filter == "active":
            st.info("No active customer profiles found. Switch to All customers or Orphans only to inspect retained profiles.")
        elif orphan_filter == "orphans":
            st.success("No orphan customer profiles found.")
        else:
            st.info("No customer profiles found for this search.")
        return

    identity = app_runtime.identity(session)
    for customer in customers:
        render_customer_row(customer, session, identity)


def render_related_section(policy, query):
    relationships = query.get_policy_relationships(policy.id)
    if not relationships:
        return

    st.markdown("#### Related Policies")
    for rel in relationships:
        other_id = rel.related_policy_id if rel.policy_id == policy.id else rel.policy_id
        other = query.get_policy_by_id(other_id)
        if not other:
            continue
        icon = RELATIONSHIP_DISPLAY.get(rel.relationship_type, ("🔗", "Related"))[0]
        carrier_line = _carrier_display(
            other.carrier_name, getattr(other, "underwriter_name", None)
        )
        st.markdown(
            f"{icon} `{other.policy_number}` — {carrier_line} "
            f"({rel.relationship_type}, {rel.confidence})"
        )


def _render_policies_tab(app_runtime):
    st.title("🗃️ Policy Database")
    _policy_database_workspace(app_runtime)


@st.fragment
def _policy_database_workspace(app_runtime):
    with app_runtime.session_scope() as session:
        actor = current_audit_actor(st.session_state)
        portfolio = app_runtime.portfolio(session, actor=actor)

        selection = render_policy_search_selectbox(portfolio, key="db_policy_search")
        st.session_state["db_policy_search_term"] = selection.term
        result = bounded_policy_search(
            portfolio,
            selection.term,
            focus_policy_id=selection.policy_id,
            limit=POLICY_SEARCH_PAGE_LIMIT,
            eager=True,
        )
        policies = result.policies
        total_match = result.total
        render_policy_search_captions(
            shown=len(policies),
            total=total_match,
            term=selection.term,
        )

        if not policies:
            st.info("No records found in database for this search.")
            return

        data_list = _build_policy_table_rows(
            policies,
            compute_completeness_score,
            search_term=selection.term,
        )

        if not data_list:
            st.warning("No policy rows to display.")
            return

        df = pd.DataFrame(data_list)

        all_cols = list(df.columns)
        strict_defaults = [
            "Status",
            "StatusText",
            "Policy#",
            "Carrier",
            "Insured",
            "Additional Interest",
            "Interest Type",
            "Effective",
            "Premium",
            "Auto Liability",
            "Cargo",
            "Vehicles",
            "Drivers",
            "Eligibility",
        ]
        default_cols = [c for c in strict_defaults if c in all_cols]

        c_title, c_popover = st.columns([6, 1])
        with c_title:
            st.subheader("📋 Policy Records")

        with c_popover:
            with st.popover("⚙️ Columns"):
                st.markdown("**Select Columns to Show**")
                cols_to_show = st.multiselect(
                    "Visible Columns", all_cols, default=default_cols, label_visibility="collapsed"
                )

        if not cols_to_show:
            st.warning("Please select at least one column to display.")
            return

        # Native dataframe: streamlit-aggrid CCv1 stays blank on Streamlit 1.56
        # with pandas 3.x (invalid NaN JSON / custom-component serialization).
        grid_state = st.dataframe(
            df[cols_to_show],
            hide_index=True,
            width="stretch",
            height=600,
            key="db_policy_records",
            on_select="rerun",
            selection_mode="single-row",
        )
        selected_indices = _dataframe_selected_indices(grid_state)
        sel_row = _selected_table_row(df, selected_indices)
        has_selection = sel_row is not None

        st.divider()

        if has_selection:
            p_id = sel_row.get("ID")
            target_pol = next((p for p in policies if p.id == p_id), None)
            if target_pol:
                b1, b2 = st.columns(2)
                with b1:
                    if st.button(
                        f"✏️ Edit Policy #{target_pol.policy_number}",
                        type="primary",
                        width="stretch",
                    ):
                        edit_policy_dialog(target_pol.id, app_runtime)
                with b2:
                    if st.button("📄 Open in Create COI", width="stretch"):
                        st.session_state["nav_request"] = "Create Documents"
                        st.session_state["nav_sub_request"] = "COI"
                        st.session_state["coi_policy_id"] = target_pol.id
                        st.rerun()
                st.markdown("#### Endorsements")
                endorsements = list(getattr(target_pol, "endorsements", []) or [])
                if endorsements:
                    end_rows = []
                    for row in endorsements:
                        end_rows.append(
                            {
                                "Type": row.endorsement_type,
                                "Effective Date": str(row.effective_date) if row.effective_date else "",
                                "Form #": row.endorsement_form_number or "",
                                "Parent Policy #": row.parent_policy_number or "",
                                "Summary": row.changes_summary or "",
                                "Created At": str(row.created_at) if row.created_at else "",
                            }
                        )
                    st.dataframe(pd.DataFrame(end_rows), hide_index=True, width="stretch")
                else:
                    st.caption("No endorsements linked to this policy yet.")
                render_related_section(target_pol, portfolio)
        else:
            st.button("✏️ Select a policy above to edit", disabled=True, width="stretch")

        if not selection.term:
            st.divider()
            with st.expander("🗑️ Danger Zone: Delete Policies"):
                del_candidates = portfolio.search_policies(None, limit=POLICY_DELETE_CANDIDATE_LIMIT)
                policy_map_del = {
                    f"{p.policy_number} | {p.insured_name}": p for p in del_candidates
                }
                selected_to_delete = st.multiselect(
                    f"Select policies to delete (up to {POLICY_DELETE_CANDIDATE_LIMIT} recently modified shown)",
                    options=list(policy_map_del.keys()),
                )
                confirm_numbers = st.text_input(
                    "Type the policy numbers to confirm, comma-separated (same set as selected, any order)",
                    key="db_delete_confirm_numbers",
                    help="Must match exactly the policy numbers of your selection.",
                )

                def _norm_policy_confirm(s: str) -> str:
                    parts = [x.strip() for x in s.replace(";", ",").split(",") if x.strip()]
                    return ",".join(sorted(parts))

                expected = ""
                if selected_to_delete:
                    nums = [policy_map_del[k].policy_number for k in selected_to_delete]
                    expected = _norm_policy_confirm(",".join(nums))
                typed = _norm_policy_confirm(confirm_numbers)
                delete_ok = bool(selected_to_delete) and typed == expected and expected

                if selected_to_delete and not delete_ok:
                    st.caption("Confirmation must list the same policy numbers as the selection.")

                if st.button(
                    f"Permanently delete {len(selected_to_delete)} item(s)",
                    type="primary",
                    disabled=not delete_ok,
                ):
                    cleanup_removed = []
                    cleanup_retained = []
                    for k in selected_to_delete:
                        pol = policy_map_del[k]
                        result = portfolio.delete_policy(pol)
                        cleanup = result.get("customer_cleanup", {})
                        customer_name = cleanup.get("customer_name")
                        if cleanup.get("deleted") and customer_name:
                            cleanup_removed.append(customer_name)
                        elif cleanup.get("reason") == "manual_or_contact_data" and customer_name:
                            cleanup_retained.append(customer_name)
                    message = f"Deleted {len(selected_to_delete)} polic{'y' if len(selected_to_delete) == 1 else 'ies'}."
                    if cleanup_removed:
                        message += f" Removed {len(set(cleanup_removed))} empty customer profile(s)."
                    if cleanup_retained:
                        message += f" Retained {len(set(cleanup_retained))} customer profile(s) with manual/contact data."
                    st.success(message)
                    st.rerun()


def page_database(app_runtime):
    tab_policies, tab_customers, tab_reports = st.tabs(
        ["📄 Policies", "👥 Customers", "📊 Reports"]
    )
    with tab_policies:
        _render_policies_tab(app_runtime)
    with tab_customers:
        with app_runtime.session_scope() as session:
            render_customers_view(session, app_runtime)
    with tab_reports:
        render_database_reports_menu(app_runtime)
