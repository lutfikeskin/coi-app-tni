import streamlit as st
import pandas as pd
from core.application.errors import StaleVersionError
from core.application.protocols import PolicyUpdatePort
from core.audit import current_audit_actor
from core.constants import POLICY_TYPES, STATUS_OPTIONS, CONFIDENCE_OPTIONS, VEHICLE_TYPES, INTEREST_TYPES, VIN_REGEX
from core.display_format import format_coverage_limit, format_deductible
from core.policy_limits import format_policy_limits, resolve_policy_limits
from utils.vehicle_utils import sanitize_vehicle_editor_rows


def history_changes_dataframe(changes: list[dict]) -> pd.DataFrame:
    """Prepare JSON history values for Streamlit's Arrow-backed dataframe."""
    rows = []
    for change in changes:
        row = dict(change)
        for key in ("old_value", "new_value"):
            if key in row:
                value = row[key]
                row[key] = "—" if value is None else str(value)
        rows.append(row)
    return pd.DataFrame(rows)


def _save_policy_update(
    service: PolicyUpdatePort,
    policy,
    payload: dict,
    *,
    expected_version: int,
) -> tuple[bool, str]:
    try:
        return service.update_policy(
            policy,
            payload,
            expected_version=expected_version,
        )
    except StaleVersionError as exc:
        return False, exc.detail


@st.dialog("✏️ Edit Policy Details", width="large")
def edit_policy_dialog(policy_id: int, app_runtime):
    with app_runtime.session_scope() as session:
        actor = current_audit_actor(st.session_state)
        service = app_runtime.portfolio(session, actor=actor)
        policy = service.get_policy_for_edit(policy_id)
        if policy is None:
            st.error("This policy no longer exists.")
            return
        _render_edit_policy_dialog(policy, service)


def _render_edit_policy_dialog(policy, service: PolicyUpdatePort):
    st.write(f"Editing Policy: **{policy.policy_number}**")
    displayed_version = int(getattr(policy, "version", 1) or 1)

    tab_details, tab_covs, tab_vehs, tab_drvs, tab_ais, tab_history = st.tabs(["📝 Details", "🛡️ Coverages", "🚙 Vehicles", "👤 Drivers", "🏢 Add'l Interests", "📜 History"])
    
    limit_display = format_policy_limits(resolve_policy_limits(policy))

    with tab_details:
        with st.form("edit_details_form"):
            col1, col2 = st.columns(2)
            
            with col1:
                new_insured = st.text_input("Insured Name", value=policy.insured_name)
                new_biz = st.text_input("Business Name", value=policy.business_name if policy.business_name else "")
                new_carrier = st.text_input("Carrier Name", value=policy.carrier_name)
                new_naic = st.text_input("NAIC #", value=policy.naic_number if policy.naic_number else "")
                new_premium = st.text_input("Premium", value=policy.premium)
                new_fin_resp = st.text_input("Fin. Resp. Name", value=policy.financial_responsibility_name if policy.financial_responsibility_name else "")
                
                st.divider()
                st.write("📋 Classification")
                curr_type = policy.policy_type if policy.policy_type in POLICY_TYPES else "unknown"
                new_type = st.selectbox("Policy Type", options=POLICY_TYPES, index=POLICY_TYPES.index(curr_type))
                
                curr_conf = policy.classification_confidence if policy.classification_confidence in CONFIDENCE_OPTIONS else "low"
                new_conf = st.selectbox("Confidence", options=CONFIDENCE_OPTIONS, index=CONFIDENCE_OPTIONS.index(curr_conf))
                
                curr_status = policy.status if policy.status in STATUS_OPTIONS else "Active"
                pending_application = (
                    policy.document_type == "application"
                    and (policy.policy_status or "").lower() != "active"
                )
                promote_application = False
                evidence_type = ""
                if pending_application:
                    st.warning("This policy came from an application and remains Pending until bound evidence is verified.")
                    new_status = "Pending"
                    st.selectbox("Status", options=["Pending"], disabled=True)
                    promote_application = st.checkbox("I verified separate bound coverage evidence")
                    evidence_type = st.selectbox(
                        "Evidence type",
                        options=["declaration_page", "certificate_of_insurance", "carrier_confirmation", "other"],
                        disabled=not promote_application,
                    )
                else:
                    new_status = st.selectbox("Status", options=STATUS_OPTIONS, index=STATUS_OPTIONS.index(curr_status))

            with col2:
                new_eff = st.date_input("Effective Date", value=policy.effective_date)
                new_exp = st.date_input("Expiration Date", value=policy.expiration_date)
                st.caption("Coverage limits (from structured coverages)")
                st.caption("To change limits, edit Coverages in Process Policies or re-extract.")
                st.text(f"Auto Liability: {limit_display['liability_limit'] or 'N/A'}")
                st.text(f"General Liability: {limit_display['general_liability_limit'] or 'N/A'}")
                st.text(f"Cargo: {limit_display['cargo_limit'] or 'N/A'}")
                st.text(f"Cargo Deductible: {limit_display['cargo_deductible'] or 'N/A'}")

            st.divider()
            st.write("📍 Address Information")
            new_addr = st.text_input("Address", value=policy.insured_address if policy.insured_address else "")
            c1, c2, c3 = st.columns([2, 1, 1])
            new_city = c1.text_input("City", value=policy.insured_city if policy.insured_city else "")
            new_state = c2.text_input("State Code", value=policy.insured_state_code if policy.insured_state_code else "")
            new_zip = c3.text_input("Zip", value=policy.insured_zip if policy.insured_zip else "")

            st.divider()
            st.write("Coverage flags (derived from coverages)")
            st.text(f"Full Collision: {'Yes' if limit_display.get('has_full_collision') else 'No'}")
            st.text(f"General Liability: {'Yes' if limit_display.get('has_general_liability') else 'No'}")
            st.text(f"Auto Liability: {'Yes' if limit_display.get('has_auto_liability') else 'No'}")

            st.markdown("<br>", unsafe_allow_html=True)
            st.warning("⚠️ **Warning**: Saving details only updates the fields above. Vehicles/Drivers are not affected.")
            
            submitted_details = st.form_submit_button("💾 Save Details", width='stretch', type="primary")
            
            if submitted_details:
                updated_data = {
                    "insured_name": new_insured,
                    "business_name": new_biz,
                    "carrier_name": new_carrier,
                    "naic_number": new_naic,
                    "premium": new_premium,
                    "effective_date": new_eff,
                    "expiration_date": new_exp,
                    "financial_responsibility_name": new_fin_resp,
                    "insured_address": new_addr,
                    "insured_city": new_city,
                    "insured_state_code": new_state,
                    "insured_zip": new_zip,
                    "policy_type": new_type,
                    "classification_confidence": new_conf,
                    "status": new_status
                }
                
                result = _save_policy_update(service,
                    policy,
                    updated_data,
                    expected_version=displayed_version,
                )
                
                if isinstance(result, tuple): success, msg = result
                else: success, msg = result, "Updated."
                
                if success:
                    if pending_application and promote_application:
                        success, msg = service.promote_application_to_active(policy.id, evidence_type)
                        if not success:
                            st.error(msg)
                            return
                    st.success(msg)
                    st.rerun()
                else:
                    st.error(msg)
                    
                    st.error(msg)
                    
    with tab_covs:
        st.subheader("🛡️ Policy Coverages")

        all_covs = list(policy.coverages or [])
        global_count = sum(1 for c in all_covs if not c.vehicle_id)
        veh_count = len(all_covs) - global_count

        if not all_covs:
            st.info("No coverages recorded for this policy.")
        else:
            st.caption(
                f"**{len(all_covs)}** total — {global_count} policy-level, "
                f"{veh_count} vehicle-specific"
            )

            # Build a vehicle-id → label map once, so every row renders fast.
            veh_label = {
                v.id: (
                    f"{v.year or ''} {v.make or ''} {v.model or ''}".strip()
                    + (f" ({v.vin[-6:]})" if v.vin else "")
                )
                for v in policy.vehicles
            }

            rows = []
            for c in all_covs:
                rows.append({
                    "Vehicle": veh_label.get(c.vehicle_id, "GLOBAL"),
                    "Code": c.coverage_code or c.type or "—",
                    "Family": c.family or "—",
                    "Limit": format_coverage_limit(c),
                    "Deductible": format_deductible(c.deductible) if c.deductible else "—",
                })

            df = pd.DataFrame(rows).sort_values(
                by=["Vehicle", "Family", "Code"], kind="stable"
            )
            st.dataframe(df, hide_index=True, width="stretch")
    with tab_vehs:
        st.subheader("Manage Vehicles")
        v_data = sanitize_vehicle_editor_rows([
            {
                "year": v.year,
                "make": v.make,
                "model": v.model,
                "vin": v.vin,
                "type": v.vehicle_type,
                "gvw": v.gvw,
                "chassis": v.chassis,
                "body": v.body,
            }
            for v in policy.vehicles
        ])
        v_df = pd.DataFrame(v_data)
        if v_df.empty: v_df = pd.DataFrame(columns=["year", "make", "model", "vin", "type", "gvw", "chassis", "body"])
        
        with st.form("edit_fleet_form"):
             
             edited_v = st.data_editor(
                 v_df, 
                 num_rows="dynamic", 
                 width='stretch', 
                 key="fleet_editor",
                 column_config={
                     "year": st.column_config.NumberColumn("Year", min_value=1900, max_value=2030, format="%d"),
                     "make": st.column_config.TextColumn("Make", required=True),
                     "model": st.column_config.TextColumn("Model"),
                     "vin": st.column_config.TextColumn("VIN", max_chars=17, validate=VIN_REGEX),
                     "type": st.column_config.SelectboxColumn("Type", options=VEHICLE_TYPES),
                     "gvw": st.column_config.NumberColumn("GVW (lbs)", format="%d"),
                     "chassis": st.column_config.TextColumn("Chassis"),
                     "body": st.column_config.TextColumn("Body")
                 }
             )
             
             save_fleet = st.form_submit_button("💾 Save Fleet Changes", type="primary")
             
             if save_fleet:
                 new_vehs_list = []
                 for _, row in edited_v.iterrows():
                     if pd.isna(row.get('vin')) and pd.isna(row.get('make')): continue
                     new_vehs_list.append({
                         "year": row.get('year'), "make": row.get('make'), "model": row.get('model'),
                         "vin": row.get('vin'), "type": row.get('type'), "gvw": row.get('gvw'),
                         "chassis": row.get('chassis'), "body": row.get('body')
                     })
                 
                 payload = {"vehicles": new_vehs_list}
                 result = _save_policy_update(service,
                     policy,
                     payload,
                     expected_version=displayed_version,
                 )
                 if isinstance(result, tuple): success, msg = result
                 else: success, msg = result, "Updated."
                 if success:
                     st.success(msg)
                     st.rerun()
                 else: st.error(msg)

    with tab_drvs:
        st.subheader("Manage Drivers")
        d_data = [{"full_name": d.full_name, "license_number": d.license_number, "is_excluded": d.is_excluded} for d in policy.drivers]
        d_df = pd.DataFrame(d_data)
        if d_df.empty: d_df = pd.DataFrame(columns=["full_name", "license_number", "is_excluded"])
        
        with st.form("edit_drivers_form"):
             edited_d = st.data_editor(
                 d_df, 
                 num_rows="dynamic", 
                 width='stretch', 
                 key="driver_editor",
                 column_config={
                     "full_name": st.column_config.TextColumn("Driver Name", required=True),
                     "license_number": st.column_config.TextColumn("License #"),
                     "is_excluded": st.column_config.CheckboxColumn("Excluded?", default=False)
                 }
             )
             save_drivers = st.form_submit_button("💾 Save Drivers", type="primary")
             if save_drivers:
                  new_d_list = []
                  for _, row in edited_d.iterrows():
                      if pd.isna(row.get('full_name')): continue
                      new_d_list.append({
                          "full_name": row.get('full_name'),
                          "license_number": row.get('license_number'),
                          "is_excluded": row.get('is_excluded')
                      })
                  
                  payload = {"drivers": new_d_list}
                  result = _save_policy_update(service,
                     policy,
                     payload,
                     expected_version=displayed_version,
                 )
                  if isinstance(result, tuple): success, msg = result
                  else: success, msg = result, "Updated."
                  if success:
                     st.success(msg)
                     st.rerun()
                  else: st.error(msg)

    with tab_ais:
        st.subheader("Manage Additional Interests")
        ai_data = [{"name": a.name, "address": a.address, "interest_type": a.interest_type} for a in policy.additional_interests]
        ai_df = pd.DataFrame(ai_data)
        if ai_df.empty: ai_df = pd.DataFrame(columns=["name", "address", "interest_type"])
        
        with st.form("edit_ais_form"):
             edited_ai = st.data_editor(
                 ai_df, 
                 num_rows="dynamic", 
                 width='stretch', 
                 key="ai_editor",
                 column_config={
                     "name": st.column_config.TextColumn("Entity Name", required=True),
                     "address": st.column_config.TextColumn("Address"),
                     "interest_type": st.column_config.SelectboxColumn(
                         "Interest Type", 
                         options=INTEREST_TYPES
                     )
                 }
             )
             
             save_ais = st.form_submit_button("💾 Save Interests", type="primary")
             
             if save_ais:
                 new_ai_list = []
                 for _, row in edited_ai.iterrows():
                     if pd.isna(row.get('name')): continue
                     new_ai_list.append({
                         "name": row.get('name'), "address": row.get('address'), "interest_type": row.get('interest_type')
                     })
                 
                 payload = {"additional_interests": new_ai_list}
                 result = _save_policy_update(service,
                     policy,
                     payload,
                     expected_version=displayed_version,
                 )
                 if isinstance(result, tuple): success, msg = result
                 else: success, msg = result, "Updated."
                 if success:
                     st.success(msg)
                     st.rerun()
                 else: st.error(msg)

    with tab_history:
        st.subheader("Changes Timeline")
        if not policy.history:
             st.info("No history recorded for this policy.")
        else:
             sorted_history = sorted(policy.history, key=lambda x: x.timestamp, reverse=True)
             for h in sorted_history:
                 ts = h.timestamp.strftime("%Y-%m-%d %H:%M:%S") if h.timestamp else "N/A"
                 with st.expander(f"Version {h.policy_version} | {ts} | {h.event_type}", expanded=False):
                     st.caption(f"Source: {h.source}")
                     if h.changes:
                         st.markdown("##### Fields Modified")
                         st.dataframe(history_changes_dataframe(h.changes), width=700, hide_index=True)
                     else:
                         st.write("No specific field changes logged.")
