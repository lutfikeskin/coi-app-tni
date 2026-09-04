# Streamlit UI (pre-HTMX-migration) — new UI work goes in web/presenters +
# web/templates; do not extend this module.

from __future__ import annotations

from collections import Counter

import pandas as pd
import streamlit as st

from core.audit import current_audit_actor
from core.platform.bitrix_config import resolve_bitrix_webhook_url
from core.platform.bitrix_scheduler import run_bitrix_sync_once
from views.bitrix_premiums_support import (
    STATUS_OPTIONS,
    filter_matches,
    importable_matches,
    match_rows,
)


def page_bitrix_premiums(app_runtime):
    st.title("Bitrix Premiums")
    st.caption("Preview Bitrix premium records, sync on a schedule, and import exact policy-number matches.")

    import_result = st.session_state.pop("bitrix_premium_import_result", None)
    if import_result:
        st.success(import_result)
    sync_result = st.session_state.pop("bitrix_sync_result", None)
    if sync_result:
        st.info(sync_result)

    settings = app_runtime.settings
    session_override = str(st.session_state.get("BITRIX_WEBHOOK_URL", "") or "").strip()
    webhook_url = resolve_bitrix_webhook_url(settings, session_override)
    secrets_configured = bool((settings.bitrix_webhook_url or "").strip())

    _render_auto_sync_panel(app_runtime, secrets_configured)

    if not webhook_url:
        with st.expander("Session webhook override", expanded=not secrets_configured):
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
                with app_runtime.session_scope() as session:
                    matches = app_runtime.bitrix_premium_import(session).fetch_preview(
                        client,
                        max_records=None if fetch_all else int(max_records),
                        stage_ids=stage_ids,
                        require_premium=premium_mode == "With premium only",
                    )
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
        "This updates premium fields for loaded rows with exact policy-number matches. "
        "Extraction- and manual-sourced premiums are not overwritten; CRM premium is still cached on the policy. "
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
        with app_runtime.session_scope() as session:
            result = app_runtime.bitrix_premium_import(
                session,
                actor=current_audit_actor(st.session_state),
            ).apply_auto_matches(importable)
        st.session_state.pop("bitrix_premium_matches", None)
        st.session_state["bitrix_premium_import_result"] = (
            f"Imported {result.updated_count:,} premiums. "
            f"{result.metadata_updated_count:,} metadata-only updates, "
            f"{result.skipped_protected_count:,} protected premiums skipped, "
            f"{result.protected_mismatch_count:,} protected mismatches (CRM differs from local), "
            f"{result.unchanged_count:,} unchanged, {result.skipped_count:,} skipped, "
            f"{result.failed_count:,} failed."
        )
        st.rerun()


def _render_auto_sync_panel(app_runtime, secrets_configured: bool) -> None:
    settings = app_runtime.settings
    with app_runtime.session_scope() as session:
        summary = app_runtime.bitrix_sync(session).latest_run_summary()
    display = summary.as_display()

    with st.expander("Auto-sync status", expanded=True):
        enabled = "Enabled" if settings.bitrix_auto_sync else "Disabled"
        st.write(
            f"Auto-sync: **{enabled}** · Interval: **{settings.bitrix_sync_interval_hours}h** · "
            f"Webhook: **{'secrets' if secrets_configured else 'session override / missing'}**"
        )
        c1, c2, c3, c4, c5, c6 = st.columns(6)
        c1.metric("Last status", display["status"])
        c2.metric("Fetched", display["fetched"])
        c3.metric("Updated", display["updated"])
        c4.metric("Protected skips", display["skipped_protected"])
        c5.metric("CRM mismatches", display["protected_mismatch"])
        c6.metric("Failed", display["failed"])
        st.caption(
            f"Last started: {display['started_at']} · Last finished: {display['finished_at']}"
        )
        st.caption(
            "When auto-sync runs, it fetches sold/AOR deals with premiums, matches exact policy "
            "numbers, and **writes auto-matched premiums** (same rules as **Import Changed Auto "
            "Matches**). Extraction- and manual-sourced display premiums are never overwritten."
        )
        if not settings.bitrix_auto_sync:
            st.info("Set `BITRIX_AUTO_SYNC=1` in secrets/env to enable scheduled sync while the app runs.")

        is_admin = bool(st.session_state.get("current_app_user_is_admin"))
        if is_admin and st.button("Sync now", type="secondary"):
            with st.spinner("Running Bitrix premium sync..."):
                try:
                    result = run_bitrix_sync_once(app_runtime, st.session_state.db_engine)
                except Exception as exc:
                    st.error(f"Bitrix sync failed: {exc}")
                    return
            if result is None:
                st.warning("Bitrix webhook URL is not configured.")
                return
            st.session_state["bitrix_sync_result"] = (
                f"Sync {result.status}: fetched={result.fetched:,}, updated={result.updated:,}, "
                f"skipped_protected={result.skipped_protected:,}, "
                f"protected_mismatch={result.protected_mismatch:,}, "
                f"metadata_updated={result.metadata_updated:,}, failed={result.failed:,}."
            )
            st.rerun()
