"""Upload and batch extraction UI for Process Policies."""

# Streamlit UI (pre-HTMX-migration) — new UI work goes in web/presenters +
# web/templates; do not extend this module.

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date

import pandas as pd
import streamlit as st

from core.audit import current_audit_actor
from core.application.extraction_runs import ExtractionRunService
from core.database import get_session
from modules.extraction.pipeline import POLICY_TYPE_ENUM

MAX_PARALLEL_WORKERS = 3


def ensure_batch_telemetry_state() -> None:
    if "batch_telemetry_today" not in st.session_state:
        st.session_state["batch_telemetry_today"] = {
            "day": date.today().isoformat(),
            "files": 0,
            "cache_hits": 0,
            "retries": 0,
            "errors": 0,
        }


def _compute_parallel_workers(total_files: int) -> int:
    if total_files <= 2:
        return 2
    if total_files <= 6:
        return 2
    return MAX_PARALLEL_WORKERS


def _friendly_extraction_error(message: str | None) -> str:
    if not message:
        return "Extraction failed with no detail. Try Force Refresh or a different PDF."
    m = str(message)
    if "Daily Quota Exceeded" in m or "STOPS:" in m:
        return (
            "Daily API budget was reached. Increase DEFAULT_DAILY_BUDGET in core/constants.py "
            "or reset usage under Settings, then try again."
        )
    if "JSON" in m or "parse" in m.lower() or "Extraction Error" in m:
        return (
            "The model response could not be parsed. Enable **Force Refresh (Bypass Cache)** "
            "and retry; if it persists, try one file at a time."
        )
    if "Quota" in m or "quota" in m:
        return "API quota or rate limit issue. Wait a moment, check your billing, and retry."
    if "API Key" in m or "api" in m.lower() and "key" in m.lower():
        return "API key problem. Add or update your Gemini key in Settings."
    if "invalid policy type" in m.lower():
        return "Invalid policy type selection. Choose a type from the list or use Auto-detect."
    return m


def _policy_type_selectbox_options() -> tuple[list[str], dict[str, str | None]]:
    manual = [pt for pt in POLICY_TYPE_ENUM if pt != "unknown"]
    labels = ["Auto-detect (recommended)"] + [pt.replace("_", " ").title() for pt in manual]
    label_to_value: dict[str, str | None] = {labels[0]: None}
    for pt, lbl in zip(manual, labels[1:]):
        label_to_value[lbl] = pt
    return labels, label_to_value


def _process_one_pdf(
    app_runtime,
    fname: str,
    content: bytes,
    api_key: str,
    force_refresh: bool,
    user_policy_type: str | None,
    correlation_id: str,
    db_engine,
):
    session = get_session(db_engine)
    try:
        data, usage, error_msg = app_runtime.extraction(session).process_pdf(
            content,
            api_key,
            status_callback=None,
            force_refresh=force_refresh,
            user_policy_type=user_policy_type,
            correlation_id=correlation_id,
        )
        return fname, data, usage, error_msg, None
    except Exception as e:
        return fname, None, None, None, str(e)
    finally:
        session.close()


def _record_extraction_audit(
    app_runtime,
    action: str,
    outcome: str,
    *,
    correlation_id: str,
    content: bytes,
    metadata: dict | None = None,
) -> None:
    with app_runtime.session_scope() as audit_session:
        app_runtime.extraction_runs(
            audit_session,
            actor=current_audit_actor(st.session_state),
        ).record_audit(
            action,
            outcome,
            correlation_id=correlation_id,
            content=content,
            metadata=metadata,
        )


def _classify_error(message: str | None) -> str:
    m = (message or "").lower()
    if any(t in m for t in ["quota", "rate limit", "429", "resource exhausted"]):
        return "rate_limit_or_quota"
    if "timeout" in m:
        return "timeout"
    if "api key" in m or ("api" in m and "key" in m):
        return "auth"
    if "json" in m or "parse" in m:
        return "parse"
    if m:
        return "other"
    return ""


def render_upload_and_extract(app_runtime, api_key: str, *, expanded: bool) -> None:
    """Render Step 1 upload widgets and run single or parallel extraction."""

    with st.expander("Step 1: Upload & Extract", expanded=expanded):
        if not api_key:
            st.warning("⚠️ Access Restricted: Please add your Gemini API Key in Settings to proceed.")

        _ptype_labels, _ptype_map = _policy_type_selectbox_options()
        preferred_default = "Commercial Auto"
        default_index = (
            _ptype_labels.index(preferred_default)
            if preferred_default in _ptype_labels
            else 0
        )
        policy_type_label = st.selectbox(
            "Policy type",
            options=_ptype_labels,
            index=default_index,
            help="Auto-detect runs classification then extraction (two model calls). "
            "A manual type skips classification and uses one extraction call with a scoped coverage registry.",
        )
        user_policy_type = _ptype_map[policy_type_label]

        uploaded_files = st.file_uploader("Drop PDF files here", type=["pdf"], accept_multiple_files=True)

        if not uploaded_files:
            st.info("👆 **Tip:** You can select multiple PDF files at once. The AI will process them sequentially.")

        opt_c1, opt_c2 = st.columns(2)
        with opt_c1:
            parallel_extract = st.checkbox(
                "Parallel extraction (adaptive max 2-3 files at a time)",
                value=False,
                help="Faster for many PDFs; retry policy is handled centrally in extraction pipeline.",
            )
        with opt_c2:
            force_refresh = st.checkbox(
                "Force Refresh (Bypass Cache)",
                value=False,
                help="Re-process files even if a cached result exists.",
            )

        if st.button("Start Extraction", type="primary") and uploaded_files:
            if not api_key:
                st.error("Missing Gemini API Key. Please add it in Settings.")
                return

            progress_bar = st.progress(0)
            status_text = st.empty()

            total_files = len(uploaded_files)
            files_map = {f.name: f.getvalue() for f in uploaded_files}
            extraction_correlation_ids = {
                fname: ExtractionRunService.new_correlation_id("extract") for fname in files_map
            }
            batch_rows = []
            batch_started = time.perf_counter()
            batch_correlation_id = ExtractionRunService.new_correlation_id("batch")
            with app_runtime.session_scope() as batch_event_session:
                app_runtime.extraction_runs(
                    batch_event_session,
                    actor=current_audit_actor(st.session_state),
                ).record_batch_event(
                    "extraction_batch_started",
                    correlation_id=batch_correlation_id,
                    status="started",
                    metadata={
                        "total_files": total_files,
                        "parallel": bool(parallel_extract),
                        "force_refresh": force_refresh,
                    },
                )
            for fname, content in files_map.items():
                _record_extraction_audit(
                    app_runtime,
                    "extraction.started",
                    "started",
                    correlation_id=extraction_correlation_ids[fname],
                    content=content,
                    metadata={
                        "mode": "manual" if user_policy_type else "auto",
                        "force_refresh": force_refresh,
                        "parallel": bool(parallel_extract),
                    },
                )

            def _record_batch(fname, ok, detail, source="", retries=0, error_class=""):
                batch_rows.append(
                    {
                        "filename": fname,
                        "status": "ok" if ok else "error",
                        "detail": detail,
                        "source": source,
                        "retries": retries,
                        "error_class": error_class,
                    }
                )

            if parallel_extract and total_files > 1:
                done = 0
                worker_count = _compute_parallel_workers(total_files)
                status_text.text(f"Parallel mode: using {worker_count} workers with retry/backoff.")
                with ThreadPoolExecutor(max_workers=worker_count) as pool:
                    futures = {
                        pool.submit(
                            _process_one_pdf,
                            app_runtime,
                            fn,
                            files_map[fn],
                            api_key,
                            force_refresh,
                            user_policy_type,
                            extraction_correlation_ids[fn],
                            st.session_state.db_engine,
                        ): fn
                        for fn in files_map
                    }
                    for fut in as_completed(futures):
                        fname, data, usage, error_msg, exc = fut.result()
                        retries_used = int((usage or {}).get("llm_retries", 0))
                        done += 1
                        progress_bar.progress(done / total_files)
                        if exc:
                            _record_extraction_audit(
                                app_runtime,
                                "extraction.failed",
                                "failure",
                                correlation_id=extraction_correlation_ids[fname],
                                content=files_map[fname],
                                metadata={"error_class": _classify_error(exc), "parallel": True},
                            )
                            st.error(f"`{fname}`: {_friendly_extraction_error(exc)}")
                            _record_batch(
                                fname,
                                False,
                                exc,
                                retries=retries_used,
                                error_class=_classify_error(exc),
                            )
                        elif data:
                            source = usage.get("source", "") if usage else ""
                            _record_extraction_audit(
                                app_runtime,
                                "extraction.cache_hit" if source == "cache" else "extraction.completed",
                                "success",
                                correlation_id=extraction_correlation_ids[fname],
                                content=files_map[fname],
                                metadata={"source": source, "cache_hit": source == "cache", "parallel": True},
                            )
                            if usage and usage.get("source") == "cache":
                                st.info(f"`{fname}`: loaded from extraction cache (no API charge).")
                            rejected = len(data.get("extraction_audit", {}).get("rejected_coverages", []))
                            if rejected:
                                st.warning(f"`{fname}`: {rejected} coverage entries were rejected by validation rules.")
                            st.session_state["temp_extracted"].append(
                                {"filename": fname, "pdf_bytes": files_map[fname], "data": data}
                            )
                            _record_batch(
                                fname,
                                True,
                                "extracted",
                                usage.get("source", "") if usage else "",
                                retries=retries_used,
                            )
                        else:
                            _record_extraction_audit(
                                app_runtime,
                                "extraction.failed",
                                "failure",
                                correlation_id=extraction_correlation_ids[fname],
                                content=files_map[fname],
                                metadata={"error_class": _classify_error(error_msg), "parallel": True},
                            )
                            st.error(f"`{fname}`: {_friendly_extraction_error(error_msg)}")
                            _record_batch(
                                fname,
                                False,
                                error_msg or "",
                                retries=retries_used,
                                error_class=_classify_error(error_msg),
                            )
                status_text.text("Extraction complete (parallel).")
            else:
                for i, (fname, content) in enumerate(files_map.items()):
                    with st.status(f"Processing `{fname}`...", expanded=True) as status:
                        def update_status(msg):
                            status.write(msg)

                        try:
                            existing = next(
                                (
                                    item
                                    for item in st.session_state["temp_extracted"]
                                    if item["filename"] == fname
                                ),
                                None,
                            )
                            if existing and not force_refresh:
                                _record_extraction_audit(
                                    app_runtime,
                                    "extraction.cache_hit",
                                    "success",
                                    correlation_id=extraction_correlation_ids[fname],
                                    content=content,
                                    metadata={"source": "session_memory", "cache_hit": True, "parallel": False},
                                )
                                status.write("Loaded from session memory (same upload session).")
                                status.update(
                                    label=f"`{fname}` Already Loaded",
                                    state="complete",
                                    expanded=False,
                                )
                                _record_batch(fname, True, "session_memory", "", retries=0)
                                continue

                            session = get_session(st.session_state.db_engine)
                            try:
                                data, usage, error_msg = app_runtime.extraction(session).process_pdf(
                                    content,
                                    api_key,
                                    status_callback=update_status,
                                    force_refresh=force_refresh,
                                    user_policy_type=user_policy_type,
                                    correlation_id=extraction_correlation_ids[fname],
                                )
                            finally:
                                session.close()

                            if usage and usage.get("source") == "cache":
                                status.write("Loaded from file hash cache (no API call).")

                            if data:
                                source = usage.get("source", "") if usage else ""
                                _record_extraction_audit(
                                    app_runtime,
                                    "extraction.cache_hit" if source == "cache" else "extraction.completed",
                                    "success",
                                    correlation_id=extraction_correlation_ids[fname],
                                    content=content,
                                    metadata={"source": source, "cache_hit": source == "cache", "parallel": False},
                                )
                                retries_used = int((usage or {}).get("llm_retries", 0))
                                rejected = len(data.get("extraction_audit", {}).get("rejected_coverages", []))
                                if rejected:
                                    status.write(f"Validation rejected {rejected} coverage entries (see review).")
                                st.session_state["temp_extracted"].append(
                                    {"filename": fname, "pdf_bytes": content, "data": data}
                                )
                                status.update(
                                    label=f"`{fname}` Processed Successfully!",
                                    state="complete",
                                    expanded=False,
                                )
                                _record_batch(
                                    fname,
                                    True,
                                    "extracted",
                                    usage.get("source", "") if usage else "",
                                    retries=retries_used,
                                )
                            else:
                                _record_extraction_audit(
                                    app_runtime,
                                    "extraction.failed",
                                    "failure",
                                    correlation_id=extraction_correlation_ids[fname],
                                    content=content,
                                    metadata={"error_class": _classify_error(error_msg), "parallel": False},
                                )
                                status.update(
                                    label=f"Extraction Failed for `{fname}`",
                                    state="error",
                                    expanded=True,
                                )
                                friendly = _friendly_extraction_error(error_msg)
                                status.write(friendly)
                                st.error(f"`{fname}`: {friendly}")
                                _record_batch(
                                    fname,
                                    False,
                                    error_msg or "",
                                    retries=0,
                                    error_class=_classify_error(error_msg),
                                )

                        except Exception as e:
                            _record_extraction_audit(
                                app_runtime,
                                "extraction.failed",
                                "failure",
                                correlation_id=extraction_correlation_ids[fname],
                                content=content,
                                metadata={"error_class": _classify_error(str(e)), "parallel": False},
                            )
                            status.update(
                                label=f"Error processing `{fname}`",
                                state="error",
                                expanded=True,
                            )
                            friendly = _friendly_extraction_error(str(e))
                            status.write(friendly)
                            st.error(f"`{fname}`: {friendly}")
                            _record_batch(
                                fname,
                                False,
                                str(e),
                                retries=0,
                                error_class=_classify_error(str(e)),
                            )

                    progress_bar.progress((i + 1) / total_files)

                status_text.text("Extraction complete! Choose an action below.")

            if batch_rows:
                rep = pd.DataFrame(batch_rows)
                st.subheader("Batch report")
                st.dataframe(rep, hide_index=True, width="stretch")
                today_key = date.today().isoformat()
                telem = st.session_state.get("batch_telemetry_today", {})
                if telem.get("day") != today_key:
                    telem = {
                        "day": today_key,
                        "files": 0,
                        "cache_hits": 0,
                        "retries": 0,
                        "errors": 0,
                    }
                telem["files"] += int(len(rep))
                telem["cache_hits"] += int((rep["source"] == "cache").sum()) if "source" in rep else 0
                telem["retries"] += int(rep["retries"].sum()) if "retries" in rep else 0
                telem["errors"] += int((rep["status"] == "error").sum()) if "status" in rep else 0
                st.session_state["batch_telemetry_today"] = telem
                if len(rep) > 1:
                    cache_hits = int((rep["source"] == "cache").sum()) if "source" in rep else 0
                    total_retries = int(rep["retries"].sum()) if "retries" in rep else 0
                    error_total = int((rep["status"] == "error").sum()) if "status" in rep else 0
                    st.caption(
                        f"Batch telemetry: cache_hits={cache_hits}, total_retries={total_retries}, errors={error_total}"
                    )
                if len(batch_rows) > 1:
                    st.download_button(
                        "Download batch report (CSV)",
                        data=rep.to_csv(index=False).encode("utf-8"),
                        file_name="extraction_batch_report.csv",
                        mime="text/csv",
                        key="batch_report_csv",
                    )

                duration_ms = int((time.perf_counter() - batch_started) * 1000)
                successes = int((rep["status"] == "ok").sum()) if "status" in rep else 0
                failures = int((rep["status"] == "error").sum()) if "status" in rep else 0
                cache_hits = int((rep["source"] == "cache").sum()) if "source" in rep else 0
                retries = int(rep["retries"].sum()) if "retries" in rep else 0
                with app_runtime.session_scope() as batch_summary_session:
                    app_runtime.extraction_runs(
                        batch_summary_session,
                        actor=current_audit_actor(st.session_state),
                    ).record_batch_event(
                        "extraction_batch_summary",
                        correlation_id=batch_correlation_id,
                        status="success",
                        duration_ms=duration_ms,
                        count_value=len(rep),
                        metadata={
                            "total_files": total_files,
                            "successes": successes,
                            "failures": failures,
                            "cache_hits": cache_hits,
                            "retries": retries,
                            "parallel": bool(parallel_extract),
                        },
                    )
