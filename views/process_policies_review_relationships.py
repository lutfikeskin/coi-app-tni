# Streamlit UI (pre-HTMX-migration) — new UI work goes in web/presenters +
# web/templates; do not extend this module.

"""Related-policy relationship UI for Process Policies review."""

from __future__ import annotations

import streamlit as st

from views.process_policies_review import _carrier_display

RELATIONSHIP_DISPLAY = {
    "renewal": ("🔄", "Possible Renewal"),
    "canceled_replaced": ("📋", "Possible Replacement"),
    "rewrite": ("✏️", "Possible Rewrite"),
    "same_customer_new_policy": ("👤", "Same Customer, New Policy"),
}


def render_related_policy(match, current_item, review_service):
    existing = match.get("policy") or {}
    rel_type = match.get("relationship_type")
    confidence = float(match.get("score") or 0.0)
    icon, label = RELATIONSHIP_DISPLAY.get(rel_type, ("🔗", "Related"))
    existing_id = existing.get("id")

    new_p = current_item["data"].get("policy", {})
    expanded_default = confidence > 0.8
    existing_carrier = _carrier_display(
        existing.get("carrier_name"), existing.get("underwriter_name")
    )
    incoming_carrier = _carrier_display(
        new_p.get("carrier_name"), new_p.get("underwriter_name")
    )
    with st.expander(
        f"{icon} {label} — `{existing.get('policy_number')}` "
        f"({existing.get('insured_name')}) — "
        f"{int(confidence * 100)}% match",
        expanded=expanded_default,
    ):
        c1, c2 = st.columns(2)
        c1.markdown(
            f"**Existing**\n\n"
            f"Number: `{existing.get('policy_number')}`\n\n"
            f"Carrier: {existing_carrier}\n\n"
            f"Insured: {existing.get('insured_name')}\n\n"
            f"Type: {existing.get('policy_type')}\n\n"
            f"Effective: {existing.get('effective_date')}\n\n"
            f"Expires: {existing.get('expiration_date')}\n\n"
            f"Status: {existing.get('policy_status', 'unknown')}"
        )
        c2.markdown(
            f"**Incoming**\n\n"
            f"Number: `{new_p.get('policy_number')}`\n\n"
            f"Carrier: {incoming_carrier}\n\n"
            f"Insured: {new_p.get('insured_name')}\n\n"
            f"Type: {current_item['data'].get('classification', {}).get('policy_type')}\n\n"
            f"Effective: {new_p.get('effective_date')}\n\n"
            f"Expires: {new_p.get('expiration_date')}"
        )

        st.divider()
        b1, _, b3 = st.columns(3)

        if rel_type == "renewal":
            if b1.button("🔄 Save as Renewal", key=f"act_renewal_{existing_id}"):
                success, msg = review_service.save_with_relationship(
                    current_item["data"], existing_id, "renewal"
                )
                if success:
                    st.success("Saved as renewal")
                    st.session_state["review_queue"].pop(0)
                    st.rerun()
                else:
                    st.warning(msg or "Save failed")

        elif rel_type in ("canceled_replaced", "rewrite"):
            if b1.button("📋 Save as Replacement", key=f"act_replace_{existing_id}"):
                success, msg = review_service.save_with_relationship(
                    current_item["data"], existing_id, rel_type
                )
                if success:
                    st.success("Saved as replacement, old policy marked replaced")
                    st.session_state["review_queue"].pop(0)
                    st.rerun()
                else:
                    st.warning(msg or "Save failed")

        elif rel_type == "same_customer_new_policy":
            if b1.button("👤 Link as Same Customer", key=f"act_link_{existing_id}"):
                success, msg = review_service.save_with_relationship(
                    current_item["data"], existing_id, "same_customer_new_policy"
                )
                if success:
                    st.success("Saved and linked as same customer")
                    st.session_state["review_queue"].pop(0)
                    st.rerun()
                else:
                    st.warning(msg or "Save failed")

        if b3.button(
            "Ignore",
            key=f"act_ignore_{existing_id}",
            help="Don't link, save as separate",
        ):
            current_item["data"]["_related_policy_candidates"] = [
                m
                for m in (current_item["data"].get("_related_policy_candidates") or [])
                if (m.get("policy") or {}).get("id") != existing_id
            ]
            st.rerun()
