"""Coverage limit fields for the Process Policies review form."""

# Streamlit UI (pre-HTMX-migration) — new UI work goes in web/presenters +
# web/templates; do not extend this module.

from __future__ import annotations

from collections.abc import Callable

import streamlit as st


def render_limit_fields(
    *,
    p: dict,
    limit_display: dict,
    confidence_map: dict,
    confidence_label_fn: Callable[[str, str, dict], str],
) -> dict[str, str]:
    """Render limit inputs and return edited values keyed for save payload."""

    st.markdown("##### Coverage Limits")
    primary_limits, cargo_limits = st.columns(2)
    with primary_limits:
        st.markdown("**Auto Liability**")
        r_liab = st.text_input(
            confidence_label_fn(
                "Combined Single / Split Limit",
                "liability_limit",
                confidence_map,
            ),
            value=limit_display.get("liability_limit") or p.get("liability_limit", ""),
        )
    with cargo_limits:
        st.markdown("**Cargo**")
        r_cargo = st.text_input(
            confidence_label_fn("Cargo Limit", "cargo_limit", confidence_map),
            value=limit_display.get("cargo_limit") or p.get("cargo_limit", ""),
        )
        r_cargo_ded = st.text_input(
            "Cargo Deductible",
            value=limit_display.get("cargo_deductible") or p.get("cargo_deductible", ""),
        )
        r_reefer = st.text_input(
            "Reefer Breakdown Limit",
            value=limit_display.get("reefer_limit") or p.get("reefer_limit", ""),
        )
        r_reefer_ded = st.text_input(
            "Reefer Breakdown Deductible",
            value=limit_display.get("reefer_deductible") or p.get("reefer_deductible", ""),
        )

    st.markdown("**General Liability**")
    gl_occ_col, gl_agg_col, gl_prod_col = st.columns(3)
    r_gl_occurrence = gl_occ_col.text_input(
        "Each Occurrence",
        value=(
            limit_display.get("gl_occurrence_limit")
            or p.get("gl_occurrence_limit")
            or p.get("general_liability_limit", "")
        ),
    )
    r_gl_aggregate = gl_agg_col.text_input(
        "General Aggregate",
        value=(
            limit_display.get("gl_general_aggregate")
            or p.get("gl_general_aggregate")
            or p.get("general_liability_aggregate", "")
        ),
    )
    r_gl_products = gl_prod_col.text_input(
        "Products/Completed Ops Aggregate",
        value=(
            limit_display.get("gl_products_completed_operations_aggregate")
            or p.get("gl_products_completed_operations_aggregate", "")
        ),
    )

    return {
        "liability_limit": r_liab,
        "gl_occurrence_limit": r_gl_occurrence,
        "gl_general_aggregate": r_gl_aggregate,
        "gl_products_completed_operations_aggregate": r_gl_products,
        "cargo_limit": r_cargo,
        "cargo_deductible": r_cargo_ded,
        "reefer_limit": r_reefer,
        "reefer_deductible": r_reefer_ded,
    }
