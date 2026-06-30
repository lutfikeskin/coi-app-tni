from __future__ import annotations

from collections import Counter

import pandas as pd
import streamlit as st

from core.audit import current_audit_actor
from core.database import get_session
from core.platform.bitrix_config import resolve_bitrix_webhook_url
from views.bitrix_premiums_support import (
    STATUS_OPTIONS,
    filter_matches,
    importable_matches,
    match_rows,
)


def page_bitrix_premiums(app_runtime):
    st.title("Bitrix Premiums")
    st.caption("Preview Bitrix premium records, then import exact policy-number matches.")

    import_result = st.session_state.pop("bitrix_premium_import_result", None)
    if import_result:
        st.success(import_result)

    session_override = str(st.session_state.get("BITRIX_WEBHOOK_URL", "") or "").strip()
    webhook_url = resolve_bitrix_webhook_url(app_runtime.settings, session_override)

    if not webhook_url:
        pasted_url = st.text_input(
            "Bitrix webhook URL",
            type="password",
            help="Stored only in this browser session. Prefer BITRIX_WEBHOOK_URL in secrets/env.",
        ).strip()
        if pasted_url:
            st.session_state["BITRIX_WEBHOOK_URL"] = pasted_url
            webhook_url = pasted_url

    controls = st.columns([1, 1, 1, 1, 2])
    with controls[0]:
        max_records = st.number_input(
            "Records",
            min_value=50,
            max_value=10000,
            value=2000,
            step=50,
        )
    with controls[1]:
        status_filter = st.selectbox("Status", STATUS_OPTIONS)
    with controls[2]:
        changed_only = st.checkbox("Changed only", value=False)
    with controls[3]:
        fetch_all = st.checkbox("All pages", value=False)
    with controls[4]:
        st.write("")
        fetch_clicked = st.button("Fetch Bitrix Premiums", type="primary", width="stretch")

    if not webhook_url:
        st.info("Add `BITRIX_WEBHOOK_URL` to Streamlit secrets/env, or paste a webhook URL above.")
        return

    stage_mode = st.radio(
        "Bitrix stage filter",
        options=("Sold/AOR only", "All stages"),
        horizontal=True,
    )
    premium_mode = st.radio(
        "Bitrix premium filter",
        options=("With premium only", "Include missing premiums"),
        horizontal=True,
    )

    if fetch_clicked:
        with st.spinner("Fetching Bitrix premium records..."):
            try:
                client = app_runtime.bitrix_client(
                    session_override=st.session_state.get("BITRIX_WEBHOOK_URL"),
                )
                stage_ids = client.sold_stage_ids() if stage_mode == "Sold/AOR only" else None
                if stage_mode == "Sold/AOR only" and not stage_ids:
                    st.warning("No sold/AOR Bitrix stages were discovered; fetching all stages instead.")
                session = get_session(st.session_state.db_engine)
                try:
                    matches = app_runtime.bitrix_premium_import(session).fetch_preview(
                        client,
                        max_records=None if fetch_all else int(max_records),
                        stage_ids=stage_ids,
                        require_premium=premium_mode == "With premium only",
                    )
                finally:
                    session.close()
            except Exception as exc:
                st.error(f"Bitrix premium preview failed: {exc}")
                return
        st.session_state["bitrix_premium_matches"] = matches

    matches = st.session_state.get("bitrix_premium_matches", [])
    if not matches:
        st.info("Click **Fetch Bitrix Premiums** to load records from Bitrix.")
        return

    counts = Counter(match.status for match in matches)
    importable = importable_matches(matches)
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Fetched", f"{len(matches):,}")
    c2.metric("Auto Match", f"{counts.get('auto_match', 0):,}")
    c3.metric("Needs Review", f"{counts.get('needs_review', 0):,}")
    c4.metric("No Match", f"{counts.get('no_match', 0):,}")
    c5.metric("Ready to Import", f"{len(importable):,}")

    filtered = filter_matches(
        matches,
        status=status_filter,
        changed_only=changed_only,
    )
    df = pd.DataFrame(match_rows(filtered))
    st.dataframe(df, hide_index=True, width="stretch")

    csv = df.to_csv(index=False).encode("utf-8")
    st.download_button(
        "Download current view",
        data=csv,
        file_name="bitrix_premium_preview.csv",
        mime="text/csv",
    )

    st.divider()
    st.subheader("Import Premiums")
    st.caption(
        "This updates only the local Premium field for loaded rows with exact policy-number matches. "
        "Rows marked needs_review or no_match are skipped."
    )
    confirm_import = st.checkbox(
        f"Confirm import of {len(importable):,} changed auto-matched premiums",
        disabled=not importable,
    )
    if st.button(
        "Import Changed Auto Matches",
        type="primary",
        disabled=not importable,
    ):
        if not confirm_import:
            st.warning("Confirm the import before applying premium updates.")
            return
        session = get_session(st.session_state.db_engine)
        try:
            result = app_runtime.bitrix_premium_import(
                session,
                actor=current_audit_actor(st.session_state),
            ).apply_auto_matches(importable)
        finally:
            session.close()
        st.session_state.pop("bitrix_premium_matches", None)
        st.session_state["bitrix_premium_import_result"] = (
            f"Imported {result.updated_count:,} premiums. "
            f"{result.unchanged_count:,} unchanged, {result.skipped_count:,} skipped, "
            f"{result.failed_count:,} failed."
        )
        st.rerun()
