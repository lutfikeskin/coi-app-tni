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
from modules.coi.holders import COIHolderError


def _record_backup_export(
    app_runtime: AppRuntime,
    action: str,
    outcome: str = "success",
    metadata: dict[str, Any] | None = None,
) -> None:
    """Streamlit on_click callback: fresh session for export audit rows."""
    with app_runtime.session_scope() as session:
        app_runtime.backup(
            session,
            actor=current_audit_actor(st.session_state),
        ).record_backup_export(action, outcome, metadata)


_BACKUP_BYTES_KEY = "settings_unified_backup_bytes"
_BACKUP_FILENAME_KEY = "settings_unified_backup_filename"


def _clear_prepared_backup() -> None:
    st.session_state.pop(_BACKUP_BYTES_KEY, None)
    st.session_state.pop(_BACKUP_FILENAME_KEY, None)


def _record_backup_export_and_clear(
    app_runtime: AppRuntime,
    action: str,
    outcome: str = "success",
    metadata: dict[str, Any] | None = None,
) -> None:
    _record_backup_export(app_runtime, action, outcome, metadata)
    _clear_prepared_backup()


def render_unified_backup_section(backup_service, app_runtime: AppRuntime) -> None:
    st.caption(
        "One local backup file includes insurance_data.db, COI holder library, "
        "and telemetry tables. Import merges records back after restart or move."
    )

    if os.path.exists("insurance_data.db"):
        if st.session_state.get(_BACKUP_BYTES_KEY) is None:
            if st.button(
                "Prepare backup download (.zip)",
                key="settings_unified_backup_prepare",
                width="stretch",
                type="secondary",
            ):
                try:
                    with st.spinner("Building backup..."):
                        st.session_state[_BACKUP_BYTES_KEY] = (
                            backup_service.build_unified_backup()
                        )
                        st.session_state[_BACKUP_FILENAME_KEY] = (
                            f"insurance_app_backup_"
                            f"{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}.zip"
                        )
                    st.rerun()
                except BackupBundleError as exc:
                    st.error(str(exc))
        else:
            st.download_button(
                "Download app data (.zip)",
                data=st.session_state[_BACKUP_BYTES_KEY],
                file_name=st.session_state.get(
                    _BACKUP_FILENAME_KEY,
                    "insurance_app_backup.zip",
                ),
                mime="application/zip",
                key="settings_unified_backup_download",
                width="stretch",
                on_click=_record_backup_export_and_clear,
                args=(
                    app_runtime,
                    "admin.backup_exported",
                    "success",
                    {"source": "unified_backup"},
                ),
            )
            if st.button(
                "Discard prepared backup",
                key="settings_unified_backup_discard",
                width="stretch",
            ):
                _clear_prepared_backup()
                st.rerun()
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
