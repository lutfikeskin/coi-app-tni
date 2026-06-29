"""Backup and import controls for Settings dialog."""

from __future__ import annotations

import os
from datetime import datetime
from typing import Any

import streamlit as st

from core.audit import current_audit_actor
from core.backup_bundle import BackupBundleError
from core.db_import import DbImportError
from core.platform.runtime import AppRuntime
from core.platform.streamlit_adapter import runtime_settings_from_streamlit
from modules.coi.holders import COIHolderError


def _app_runtime_from_session() -> AppRuntime:
    return AppRuntime(
        engine=st.session_state.db_engine,
        settings=runtime_settings_from_streamlit(st),
    )


def _record_backup_export(
    action: str,
    outcome: str = "success",
    metadata: dict[str, Any] | None = None,
) -> None:
    """Streamlit on_click callback: fresh session for export audit rows."""
    runtime = _app_runtime_from_session()
    with runtime.session_scope() as session:
        runtime.backup(
            session,
            actor=current_audit_actor(st.session_state),
        ).record_backup_export(action, outcome, metadata)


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
                on_click=_record_backup_export,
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
