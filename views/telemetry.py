from __future__ import annotations

from datetime import datetime

import pandas as pd
import streamlit as st

from core.application.telemetry_queries import (
    RANGE_OPTIONS,
    build_window as _build_window,
    coi_stats as _coi_stats,
    delta,
    extraction_stats as _extraction_stats,
)


def page_telemetry(app_runtime):
    st.title("Telemetry")
    st.markdown(
        "Operational view for document extraction, COI production, cache efficiency, and Gemini usage."
    )

    range_col, refresh_col = st.columns([2, 3])
    with range_col:
        range_label = st.selectbox(
            "Time range",
            options=list(RANGE_OPTIONS.keys()),
            index=2,
            help="Filters durable telemetry in app_events and api_usage.",
        )
    with refresh_col:
        st.caption(f"Last refresh: {datetime.now().strftime('%I:%M %p')}")

    with app_runtime.session_scope() as session:
        queries = app_runtime.telemetry_queries(session)
        dashboard = queries.dashboard(range_label)
        window = dashboard.window
        extraction = dashboard.extraction
        extraction_prev = dashboard.previous_extraction
        coi = dashboard.coi
        coi_prev = dashboard.previous_coi
        usage = dashboard.usage
        usage_prev = dashboard.previous_usage
        retries = dashboard.retries
        retries_prev = dashboard.previous_retries

        if dashboard.health_tone == "critical":
            st.error(f"Status: {dashboard.health_label} - {dashboard.health_note}")
        elif dashboard.health_tone == "watch":
            st.warning(f"Status: {dashboard.health_label} - {dashboard.health_note}")
        else:
            st.success(f"Status: {dashboard.health_label} - {dashboard.health_note}")

        d_extractions, _ = delta(extraction["total"], extraction_prev["total"])
        d_failure, _ = delta(
            extraction["failure_rate"],
            extraction_prev["failure_rate"],
            inverse=True,
        )
        d_coi, _ = delta(coi["total"], coi_prev["total"])
        d_spend, _ = delta(usage.spend, usage_prev.spend)
        d_cache, _ = delta(extraction["cache_hits"], extraction_prev["cache_hits"])
        d_retries, _ = delta(retries, retries_prev, inverse=True)
        d_latency, _ = delta(
            usage.avg_latency_ms,
            usage_prev.avg_latency_ms,
            inverse=True,
        )

        c1, c2, c3, c4 = st.columns(4)
        with c1:
            st.metric(
                "Extractions",
                f"{extraction['total']:,}",
                delta=d_extractions,
                help="Started or completed jobs",
            )
        with c2:
            st.metric(
                "Failure Rate",
                f"{extraction['failure_rate']:.1f}%",
                delta=d_failure,
                delta_color="inverse",
                help=f"{extraction['failed']} failures",
            )
        with c3:
            st.metric(
                "COIs Generated",
                f"{coi['total']:,}",
                delta=d_coi,
                help=f"{coi['single']} single COIs - {coi['bulk']} COIs generated in bulk mode",
            )
        with c4:
            st.metric(
                "LLM Spend",
                f"${usage.spend:.4f}",
                delta=d_spend,
                help=f"{usage.calls} calls",
            )

        c5, c6, c7, c8 = st.columns(4)
        with c5:
            st.metric(
                "Cache Hits",
                f"{extraction['cache_hits']:,}",
                delta=d_cache,
                help="Avoided API extraction calls",
            )
        with c6:
            st.metric(
                "LLM Calls",
                f"{usage.calls:,}",
                delta=f"{usage.success} ok / {usage.issues} issue",
                help="api_usage ledger",
            )
        with c7:
            st.metric(
                "Retries",
                f"{retries:,}",
                delta=d_retries,
                delta_color="inverse",
                help="Retry pressure",
            )
        with c8:
            st.metric(
                "Avg LLM Latency",
                f"{usage.avg_latency_ms:,} ms",
                delta=d_latency,
                delta_color="inverse",
                help="Mean generate_content latency",
            )

        st.divider()
        left, right = st.columns(2)
        with left:
            st.subheader("Extraction Outcomes")
            extraction_df = pd.DataFrame(
                [
                    {"Outcome": "API success", "Count": extraction["completed_success"]},
                    {"Outcome": "Cache hit", "Count": extraction["completed_cache"]},
                    {
                        "Outcome": "Non-extractable",
                        "Count": extraction["completed_non_extractable"],
                    },
                    {"Outcome": "Failed", "Count": extraction["failed"]},
                ]
            ).set_index("Outcome")
            st.bar_chart(extraction_df, color="#005AA9")
            st.caption(
                f"Average successful extraction duration: {extraction['avg_duration_ms']:,} ms"
            )

        with right:
            st.subheader("COI Production")
            coi_df = pd.DataFrame(
                [
                    {"Type": "Single COIs", "Count": coi["single"]},
                    {"Type": "Bulk-generated COIs", "Count": coi["bulk"]},
                    {"Type": "Failures", "Count": coi["failures"]},
                ]
            ).set_index("Type")
            st.bar_chart(coi_df, color="#005AA9")
            st.caption(
                "Bulk mode counts each generated COI inside the ZIP, not just the bulk run."
            )
            st.caption(
                f"{coi['issued']:,} COIs delivered (downloaded or drafted) in range."
            )

        st.divider()
        st.subheader("Top Additional Insureds")
        holder_type = st.selectbox(
            "Interest type",
            ["All Types", "Additional Insured", "Certificate Holder", "Lienholder"],
            key="telemetry_top_holder_type",
        )
        top_holders_df = queries.top_additional_insureds_dataframe(
            window,
            interest_type=None if holder_type == "All Types" else holder_type,
        )
        if top_holders_df.empty:
            st.info("No additional interests recorded yet.")
        else:
            st.dataframe(top_holders_df, hide_index=True, width="stretch")
        st.caption(
            "Policies/Customers count every policy that lists the holder as an additional "
            "interest (all time). COIs issued counts delivered COIs (download or Gmail "
            "draft) in the selected time range."
        )

        st.divider()
        st.subheader("LLM Usage")
        u1, u2, u3 = st.columns(3)
        u1.metric("Input Tokens", f"{usage.input_tokens:,}")
        u2.metric("Output Tokens", f"{usage.output_tokens:,}")
        u3.metric("Cost", f"${usage.spend:.5f}")

        by_type_df = queries.usage_by_type_dataframe(window)
        if not by_type_df.empty:
            st.dataframe(by_type_df, hide_index=True, width="stretch")
        else:
            st.info("No LLM usage rows for this range.")

        st.divider()
        st.subheader("Recent Incidents")
        incidents_df = queries.incident_dataframe(window)
        if incidents_df.empty:
            st.success("No incidents in selected range.")
        else:
            st.dataframe(incidents_df, hide_index=True, width="stretch")

        st.divider()
        st.subheader("Event Summary")
        summary_df = queries.event_summary_dataframe(days=window.days or 36500)
        if not summary_df.empty:
            st.dataframe(summary_df, hide_index=True, width="stretch")
        else:
            st.info("No telemetry events for this range.")

        with st.expander("Raw recent app events", expanded=False):
            events_df = queries.event_dataframe(window)
            if events_df.empty:
                st.caption("No recent app events.")
            else:
                st.dataframe(events_df, hide_index=True, width="stretch")

        with st.expander("Raw recent LLM usage rows", expanded=False):
            usage_df = queries.usage_dataframe(window)
            if usage_df.empty:
                st.caption("No recent usage rows.")
            else:
                st.dataframe(usage_df, hide_index=True, width="stretch")
