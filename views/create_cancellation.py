"""Cancellation document creation page (placeholder)."""

from __future__ import annotations

import streamlit as st

from core.platform.runtime import AppRuntime


def page_create_cancellation(app_runtime: AppRuntime) -> None:
    del app_runtime
    st.title("Cancellation")
    st.info("Cancellation document generation is coming soon.")
