"""No Loss Statement document creation page (placeholder)."""

from __future__ import annotations

import streamlit as st

from core.platform.runtime import AppRuntime


def page_create_no_loss_statement(app_runtime: AppRuntime) -> None:
    del app_runtime
    st.title("No Loss Statement")
    st.info("No Loss Statement document generation is coming soon.")
