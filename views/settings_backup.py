"""Backup and import controls for Settings dialog."""

# Streamlit UI (pre-HTMX-migration) — new UI work goes in web/presenters +
# web/templates; do not extend this module.

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import streamlit as st

from core.audit import current_audit_actor
from core.backup_bundle import BackupBundleError
from core.db_import import DbImportError
from core.platform.runtime import AppRuntime
from modules.coi.holders import COIHolderError


_BACKUP_PATH_KEY = "settings_unified_backup_path"
_BACKUP_FILENAME_KEY = "settings_unified_backup_filename"
_BACKUP_SIZE_KEY = "settings_unified_backup_size_bytes"
_BACKUP_CREATED_KEY = "settings_unified_backup_created_at"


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


def _clear_prepared_backup_metadata() -> None:
    for key in (
        _BACKUP_PATH_KEY,
        _BACKUP_FILENAME_KEY,
        _BACKUP_SIZE_KEY,
        _BACKUP_CREATED_KEY,
    ):
        st.session_state.pop(key, None)


def _cleanup_prepared_backup_file(app_runtime: AppRuntime, path: str | None) -> None:
    if not path:
        return
    with app_runtime.session_scope() as session:
        app_runtime.backup(
            session,
            actor=current_audit_actor(st.session_state),
        ).cleanup_prepared_backup(path)


def _clear_prepared_backup(app_runtime: AppRuntime) -> None:
    path = st.session_state.get(_BACKUP_PATH_KEY)
    _cleanup_prepared_backup_file(app_runtime, path if isinstance(path, str) else None)
    _clear_prepared_backup_metadata()


def _record_backup_export_and_clear(
    app_runtime: AppRuntime,
    action: str,
    outcome: str = "success",
    metadata: dict[str, Any] | None = None,
) -> None:
    path = st.session_state.get(_BACKUP_PATH_KEY)
    _record_backup_export(app_runtime, action, outcome, metadata)
    _cleanup_prepared_backup_file(app_runtime, path if isinstance(path, str) else None)
    _clear_prepared_backup_metadata()


def _prepared_backup_is_ready() -> bool:
    path = st.session_state.get(_BACKUP_PATH_KEY)
    return isinstance(path, str) and Path(path).is_file()


def render_unified_backup_section(backup_service, app_runtime: AppRuntime) -> None:
    st.caption(
        "One local backup file includes insurance_data.db, COI holder library, "
        "and telemetry tables. Import merges records back after restart or move. "
        "Prepare writes a temporary zip under .cache/backups/; session state keeps "
        "only the file path, never the zip bytes."
    )

    # Drop stale metadata when the prepared file was deleted externally.
    if st.session_state.get(_BACKUP_PATH_KEY) and not _prepared_backup_is_ready():
        _clear_prepared_backup_metadata()

    if os.path.exists("insurance_data.db"):
        if not _prepared_backup_is_ready():
            if st.button(
                "Prepare backup download (.zip)",
                key="settings_unified_backup_prepare",
                width="stretch",
                type="secondary",
            ):
                try:
                    with st.spinner("Building backup..."):
                        prepared = backup_service.prepare_unified_backup_file()
                        st.session_state[_BACKUP_PATH_KEY] = str(prepared.path)
                        st.session_state[_BACKUP_FILENAME_KEY] = prepared.filename
                        st.session_state[_BACKUP_SIZE_KEY] = prepared.size_bytes
                        st.session_state[_BACKUP_CREATED_KEY] = prepared.created_at
                    st.rerun()
                except BackupBundleError as exc:
                    st.error(str(exc))
        else:
            path = st.session_state[_BACKUP_PATH_KEY]
            try:
                download_bytes = backup_service.read_prepared_backup_bytes(path)
            except BackupBundleError as exc:
                st.error(str(exc))
                _clear_prepared_backup(app_runtime)
                st.rerun()
                return

            size_bytes = int(st.session_state.get(_BACKUP_SIZE_KEY) or len(download_bytes))
            st.caption(f"Prepared backup ready ({size_bytes:,} bytes). Download clears the temp file.")
            st.download_button(
                "Download app data (.zip)",
                data=download_bytes,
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
                    {"source": "unified_backup", "size_bytes": size_bytes},
                ),
            )
            if st.button(
                "Discard prepared backup",
                key="settings_unified_backup_discard",
                width="stretch",
            ):
                _clear_prepared_backup(app_runtime)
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
