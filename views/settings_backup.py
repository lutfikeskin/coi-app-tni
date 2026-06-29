"""Backup and import controls for Settings dialog."""

from __future__ import annotations

import os
from datetime import datetime

import streamlit as st

from core.backup_bundle import BackupBundleError
from core.db_import import DbImportError
from modules.coi.holders import COIHolderError


def render_unified_backup_section(backup_service) -> None:
    st.caption(
        "One local backup file includes insurance_data.db, COI holder library, "
        "and telemetry tables. Import merges records back after restart or move."
    )

    if os.path.exists("insurance_data.db"):
        try:
            backup_bytes = backup_service.build_unified_backup()
            st.download_button(
                "Backup app data (.zip)",
                data=backup_bytes,
                file_name=f"insurance_app_backup_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}.zip",
                mime="application/zip",
                key="settings_unified_backup_download",
                width="stretch",
                on_click=backup_service.record_backup_export,
                args=("admin.backup_exported", "success", {"source": "unified_backup"}),
            )
        except BackupBundleError as exc:
            st.error(str(exc))
    else:
        st.warning("No insurance_data.db file found in the project root.")

    uploaded_bundle = st.file_uploader(
        "Import app backup (.zip)",
        type=["zip"],
        key="settings_unified_backup_upload",
    )
    if uploaded_bundle is None:
        return

    if st.button(
        "Merge imported app backup",
        type="primary",
        key="settings_unified_backup_merge_btn",
        width="stretch",
    ):
        try:
            result = backup_service.import_unified_backup(uploaded_bundle.getvalue())
            st.session_state.coi_companies = backup_service.load_holder_library()
            st.success(
                "Imported backup: "
                f"{result.database.imported_policies} policies, "
                f"{result.database.imported_customers} customers, "
                f"{result.holders.imported} holders, "
                f"{result.telemetry.imported_app_events} app events, "
                f"{result.telemetry.imported_api_usage} API usage rows, "
                f"{result.telemetry.imported_audit_events} audit events."
            )
            warnings = []
            warnings.extend(result.database.errors[:5])
            warnings.extend(result.holders.errors[:5])
            warnings.extend(result.telemetry.errors[:5])
            if warnings:
                st.warning("\n".join(warnings[:10]))
            st.rerun()
        except (BackupBundleError, COIHolderError, DbImportError) as exc:
            st.error(str(exc))


# Legacy split controls kept for direct calls/tests; Settings uses unified section.
def render_database_backup_section(backup_service) -> None:
    st.caption(
        "Back up or merge policies from another insurance_data.db file. "
        "Merge skips policies whose policy number already exists."
    )
    if os.path.exists("insurance_data.db"):
        with open("insurance_data.db", "rb") as f:
            st.download_button(
                "Backup database (.db)",
                data=f.read(),
                file_name="insurance_data.db",
                key="settings_db_backup_download",
                width="stretch",
                on_click=backup_service.record_backup_export,
                args=("admin.backup_exported", "success", {"source": "database_backup"}),
            )
    else:
        st.warning("No insurance_data.db file found in the project root.")

    uploaded_db = st.file_uploader(
        "Import database (.db)",
        type=["db"],
        key="settings_db_import_upload",
    )
    if uploaded_db is None:
        return

    preview = None
    try:
        preview = backup_service.preview_database_import(uploaded_db.getvalue())
        st.caption(
            f"File has {preview.policy_count} policies and "
            f"{preview.customer_count} customers."
        )
    except DbImportError as exc:
        st.error(str(exc))
        return

    if st.button(
        "Merge imported database",
        type="primary",
        disabled=preview is None,
        key="settings_db_import_merge_btn",
    ):
        try:
            merge_result = backup_service.merge_database_import(uploaded_db.getvalue())
            st.success(
                f"Imported {merge_result.imported_policies} policies, "
                f"skipped {merge_result.skipped_duplicates} duplicates, "
                f"added {merge_result.imported_customers} customers, "
                f"{merge_result.imported_relationships} relationships."
            )
            if merge_result.errors:
                st.warning("\n".join(merge_result.errors[:5]))
            st.rerun()
        except DbImportError as exc:
            st.error(str(exc))


def render_holder_library_section(backup_service) -> None:
    st.caption(
        f"Holder library file: {backup_service.holder_library_path_display()}. "
        "Saves persist across restarts. Export before moving to another machine."
    )
    col1, col2 = st.columns(2)
    with col1:
        st.download_button(
            "Export holder library (JSON)",
            data=backup_service.export_holder_library(),
            file_name="coi_holders.json",
            mime="application/json",
            key="settings_holder_export",
            width="stretch",
            on_click=backup_service.record_backup_export,
            args=("admin.holder_exported", "success", {"source": "holder_library"}),
        )
    with col2:
        if st.button("Reload holder library", key="settings_holder_reload", width="stretch"):
            st.session_state.coi_companies = backup_service.load_holder_library()
            backup_service.record_holder_reload()
            st.rerun()

    uploaded_json = st.file_uploader(
        "Import holder library (.json)",
        type=["json"],
        key="settings_holder_import_upload",
    )
    if uploaded_json is None:
        return

    if st.button("Merge imported holder library", key="settings_holder_merge_btn"):
        try:
            result = backup_service.merge_holder_library(uploaded_json.getvalue())
            st.session_state.coi_companies = backup_service.load_holder_library()
            st.success(
                f"Imported {result.imported} holders, "
                f"skipped {result.skipped_duplicates} duplicates."
            )
            if result.errors:
                st.warning("\n".join(result.errors[:5]))
            st.rerun()
        except COIHolderError as exc:
            st.error(str(exc))
