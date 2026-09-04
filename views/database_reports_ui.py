# Streamlit UI (pre-HTMX-migration) — new UI work goes in web/presenters +
# web/templates; do not extend this module.

"""Reports menu UI for the Database page."""

from __future__ import annotations

import streamlit as st

from core.audit import current_audit_actor
from core.constants import (
    DATABASE_REPORT_LARGE_WARNING_THRESHOLD,
    INTEREST_TYPES,
)

REPORT_OPTIONS = {
    "full_policy_database": "Full Policy Database",
    "search_results_all": "Search Results (All Matches)",
    "portfolio_summary": "Portfolio Summary",
    "expiring_policies": "Expiring Policies",
    "customer_directory": "Customer Directory",
    "additional_interests": "Additional Interests",
}

EXPIRING_DAY_OPTIONS = {
    "30 days": 30,
    "60 days": 60,
    "90 days": 90,
}

DB_REPORT_CACHE_KEY = "db_report_cache"


def _record_report_download(*, portfolio, cache: dict, report_format: str) -> None:
    portfolio.record_database_export(
        scope=cache["scope"],
        report_format=report_format,
        policy_count=cache.get("policy_count", 0),
        customer_count=cache.get("customer_count", 0),
        additional_interest_count=cache.get("additional_interest_count", 0),
        search_term=cache.get("search_term"),
    )


def _estimate_label(report_key: str, estimate: int) -> str:
    if report_key == "customer_directory":
        return f"{estimate:,} customer(s)"
    if report_key == "additional_interests":
        return f"{estimate:,} additional interest row(s)"
    return f"{estimate:,} policy row(s)"


def render_database_reports_menu(app_runtime) -> None:
    st.caption(
        "Generate whole-database exports. Reports are built server-side across all matching "
        "records, not just the 100-row table view."
    )

    with app_runtime.session_scope() as session:
        actor = current_audit_actor(st.session_state)
        portfolio = app_runtime.portfolio(session, actor=actor)
        reports = app_runtime.database_reports(session, actor=actor)

        report_key = st.selectbox(
            "Report type",
            options=list(REPORT_OPTIONS.keys()),
            format_func=lambda key: REPORT_OPTIONS[key],
            key="db_report_type",
        )

        expiring_days = 30
        if report_key == "expiring_policies":
            expiring_label = st.selectbox(
                "Expiration window",
                options=list(EXPIRING_DAY_OPTIONS.keys()),
                key="db_report_expiring_window",
            )
            expiring_days = EXPIRING_DAY_OPTIONS[expiring_label]

        additional_interest_name = None
        additional_interest_type = None
        if report_key == "additional_interests":
            additional_interest_name = (
                st.text_input(
                    "Additional Interest name",
                    key="db_report_interest_name",
                    placeholder="Leave blank for all names",
                ).strip()
                or None
            )
            selected_interest_type = st.selectbox(
                "Interest type",
                options=["All Types", *INTEREST_TYPES],
                key="db_report_interest_type",
            )
            if selected_interest_type != "All Types":
                additional_interest_type = selected_interest_type

        search_term = st.session_state.get("db_policy_search_term")
        if not search_term:
            raw_search = st.session_state.get("db_policy_search")
            if isinstance(raw_search, str):
                search_term = raw_search.strip() or None
            else:
                search_term = None

        if report_key == "search_results_all":
            if search_term:
                st.info(f"Search term: `{search_term}`")
            else:
                st.warning("Enter a search term on the Policies tab to export all matching policies.")

        report_signature = (
            report_key,
            search_term if report_key == "search_results_all" else None,
            expiring_days if report_key == "expiring_policies" else None,
            additional_interest_name if report_key == "additional_interests" else None,
            additional_interest_type if report_key == "additional_interests" else None,
        )
        estimate = reports.estimate_report_size(
            report_key,
            search_term=search_term,
            days=expiring_days,
            additional_interest_name=additional_interest_name,
            additional_interest_type=additional_interest_type,
        )
        st.caption(f"Estimated size: {_estimate_label(report_key, estimate)}")
        if estimate > DATABASE_REPORT_LARGE_WARNING_THRESHOLD:
            st.warning("Large dataset — report generation may take a moment.")

        generate_disabled = estimate <= 0 or (
            report_key == "search_results_all" and not search_term
        )

        if st.button(
            "Generate report",
            type="primary",
            disabled=generate_disabled,
            key="db_report_generate",
        ):
            with st.spinner("Building report…"):
                bundle = reports.build_report(
                    report_key,
                    search_term=search_term,
                    days=expiring_days,
                    additional_interest_name=additional_interest_name,
                    additional_interest_type=additional_interest_type,
                )
                st.session_state[DB_REPORT_CACHE_KEY] = {
                    "excel_bytes": bundle.excel_bytes,
                    "csv_bytes": bundle.csv_bytes,
                    "filename_stem": bundle.filename_stem,
                    "scope": bundle.scope,
                    "policy_count": bundle.policy_count,
                    "customer_count": bundle.customer_count,
                    "additional_interest_count": bundle.additional_interest_count,
                    "search_term": bundle.search_term,
                    "report_key": report_key,
                    "signature": report_signature,
                }
            st.success("Report ready for download.")

        cache = st.session_state.get(DB_REPORT_CACHE_KEY)
        if cache and cache.get("signature") == report_signature:
            st.caption(
                f"Ready: {REPORT_OPTIONS.get(cache.get('report_key', ''), cache.get('scope', 'report'))}"
            )
            excel_col, csv_col = st.columns(2)
            with excel_col:
                st.download_button(
                    "Download Excel (.xlsx)",
                    data=cache["excel_bytes"],
                    file_name=f"{cache['filename_stem']}.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    key="db_report_download_excel",
                    on_click=_record_report_download,
                    kwargs={
                        "portfolio": portfolio,
                        "cache": cache,
                        "report_format": "excel",
                    },
                )
            with csv_col:
                csv_name = (
                    f"{cache['filename_stem']}.csv"
                    if cache.get("report_key") in {
                        "expiring_policies",
                        "customer_directory",
                        "additional_interests",
                    }
                    else f"{cache['filename_stem']}_csv.zip"
                )
                csv_mime = (
                    "text/csv"
                    if cache.get("report_key") in {
                        "expiring_policies",
                        "customer_directory",
                        "additional_interests",
                    }
                    else "application/zip"
                )
                st.download_button(
                    "Download CSV",
                    data=cache["csv_bytes"],
                    file_name=csv_name,
                    mime=csv_mime,
                    key="db_report_download_csv",
                    on_click=_record_report_download,
                    kwargs={
                        "portfolio": portfolio,
                        "cache": cache,
                        "report_format": "csv",
                    },
                )
