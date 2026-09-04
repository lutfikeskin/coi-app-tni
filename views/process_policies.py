# Streamlit UI (pre-HTMX-migration) — new UI work goes in web/presenters +
# web/templates; do not extend this module.

from __future__ import annotations

import streamlit as st

from core.audit import current_audit_actor
from core.database import get_session
from views.process_policies_extraction import ensure_batch_telemetry_state, render_upload_and_extract
from views.process_policies_review import render_review_queue


def page_process_policies(api_key, app_runtime):
    st.title("📤 Process Policies")
    st.markdown("Upload policies, review the extraction, and save to your database.")

    if "review_queue" not in st.session_state:
        st.session_state["review_queue"] = []

    if "temp_extracted" not in st.session_state:
        st.session_state["temp_extracted"] = []

    tab_upload, tab_manual = st.tabs(["📄 Upload & Extract", "✍️ Manual Entry"])

    with tab_upload:
        expanded_upload = not (bool(st.session_state["review_queue"]) or bool(st.session_state["temp_extracted"]))
        ensure_batch_telemetry_state()
        render_upload_and_extract(app_runtime, api_key, expanded=expanded_upload)

        if st.session_state["temp_extracted"]:
            st.divider()
            st.subheader(f"Extraction Complete ({len(st.session_state['temp_extracted'])} files)")
            st.info("What would you like to do with these policies?")

            d_col1, d_col2 = st.columns(2)

            if d_col1.button("🔍 Review Individually (Side-by-Side)", width="stretch"):
                st.session_state["review_queue"].extend(st.session_state["temp_extracted"])
                st.session_state["temp_extracted"] = []
                st.rerun()

            if d_col2.button("💾 Save All to Database (Skip Review)", type="primary", width="stretch"):
                session = get_session(st.session_state.db_engine)
                service = app_runtime.policy_review(
                    session,
                    actor=current_audit_actor(st.session_state),
                )

                try:
                    result = service.save_extracted_batch(st.session_state["temp_extracted"])
                    st.session_state["review_queue"].extend(result.review_items)
                    for notice in result.notices:
                        st.toast(notice.message, icon="⚠️")

                    st.success(result.summary_message)
                    st.session_state["temp_extracted"] = []
                    st.rerun()

                except Exception as e:
                    st.error(f"Bulk Save Error: {e}")
                finally:
                    session.close()

    with tab_manual:
        st.subheader("Manual Policy Entry")
        st.markdown("Manually enter policy details if you cannot upload a PDF.")

        with st.form("manual_entry_form"):
            col1, col2 = st.columns(2)
            with col1:
                m_carrier = st.text_input("Carrier Name")
                m_underwriter = st.text_input("Underwriter Name (Legal Entity)")
                m_pol_num = st.text_input("Policy Number *")
                m_naic = st.text_input("NAIC Code")
                m_premium = st.text_input("Premium", value="$0.00")

            with col2:
                m_eff = st.date_input("Effective Date")
                m_exp = st.date_input("Expiration Date")
                m_type = st.selectbox(
                    "Policy Type",
                    options=[
                        "personal_auto",
                        "commercial_auto",
                        "general_liability",
                        "bop",
                        "commercial_package",
                        "umbrella",
                        "motor_truck_cargo",
                        "unknown",
                    ],
                    index=1,
                )
                m_conf = st.selectbox("Confidence", options=["high", "medium", "low"], index=0)

            st.divider()
            m_ins_name = st.text_input("Insured Name *")
            m_ins_addr = st.text_input("Insured Address")
            ic1, ic2, ic3 = st.columns(3)
            m_city = ic1.text_input("City")
            m_state = ic2.text_input("State")
            m_zip = ic3.text_input("Zip")

            st.divider()
            l1, l2, l3, l4 = st.columns(4)
            m_liab = l1.text_input("Liability Limit")
            m_gl_limit = l2.text_input("GL Limit")
            m_cargo = l3.text_input("Cargo Limit")
            m_cargo_ded = l4.text_input("Cargo Deductible")

            n1, n2, n3, n4, n5 = st.columns(5)
            m_um = n1.text_input("UM/UIM")
            m_med = n2.text_input("Med Pay")
            m_pip = n3.text_input("PIP")
            m_comp = n4.text_input("Comp Ded")
            m_coll = n5.text_input("Coll Ded")

            f1, f2, f3 = st.columns(3)
            with f1:
                st.caption("Coverage flags are derived from coverages on save.")

            st.markdown("*Required Fields")
            submitted_manual = st.form_submit_button("💾 Save Manual Policy", type="primary", width="stretch")

            if submitted_manual:
                if not m_pol_num or not m_ins_name:
                    st.error("Policy Number and Insured Name are required.")
                else:
                    session = get_session(st.session_state.db_engine)
                    service = app_runtime.policy_review(
                        session,
                        actor=current_audit_actor(st.session_state),
                    )
                    try:
                        acc_type = service.account_type_for_policy_type(m_type)

                        policy_payload = {
                            "carrier_name": m_carrier,
                            "underwriter_name": m_underwriter,
                            "naic_number": m_naic,
                            "policy_number": m_pol_num,
                            "effective_date": m_eff,
                            "expiration_date": m_exp,
                            "insured_name": m_ins_name,
                            "insured_address": m_ins_addr,
                            "insured_city": m_city,
                            "insured_state_code": m_state,
                            "insured_zip": m_zip,
                            "premium": m_premium,
                            "liability_limit": m_liab,
                            "general_liability_limit": m_gl_limit,
                            "cargo_limit": m_cargo,
                            "cargo_deductible": m_cargo_ded,
                            "um_uim_limit": m_um,
                            "med_pay_limit": m_med,
                            "pip_limit": m_pip,
                            "comp_deductible": m_comp,
                            "coll_deductible": m_coll,
                            "policy_type": m_type,
                            "account_type": acc_type,
                            "classification_confidence": m_conf,
                            "classification_signals": ["Manual Entry"],
                        }

                        success, msg = service.save_manual_policy(policy_payload)
                        if success:
                            st.toast(f"Policy {m_pol_num} saved successfully!", icon="✅")
                        else:
                            st.error(f"Error: {msg}")

                    except Exception as e:
                        st.error(f"Save failed: {e}")
                    finally:
                        session.close()

    render_review_queue(app_runtime)
