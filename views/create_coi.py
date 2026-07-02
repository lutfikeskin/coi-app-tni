import re
import time
from typing import Any

import streamlit as st
from streamlit_pdf_viewer import pdf_viewer

from core.application.coi_workflow import (
    COIWorkflowService,
    build_gmail_compose_url as workflow_build_gmail_compose_url,
    safe_coi_pdf_filename as _safe_coi_pdf_filename,
    validate_coi_generation as workflow_validate_coi_generation,
)
from core.audit import current_audit_actor
from core.database import get_session
from core.display_format import format_limit_for_pdf
from core.policy_limits import format_policy_limits, resolve_policy_limits
from modules.coi.constants import (
    GL_CUSTOM_FIELD_SPECS,
    GL_FIRE_DEFAULT,
    GL_LIMITS_DEFAULT,
    GL_LIMITS_OPTION_1M,
    GL_LIMITS_OPTION_2M,
    GL_LIMITS_OPTIONS,
    GL_MED_DEFAULT,
    GL_OCCURRENCE_PRESET,
    GL_PRESET_AGGREGATE,
)
from utils.naic_utils import resolve_naic_number
from views.coi.bulk_ui import (
    _build_bulk_holder_data,
    _bulk_review_display_rows,
    _bulk_review_row,
    _merge_bulk_operation_results,
    _render_bulk_generation,
)
from views.coi.form_state import (
    COI_TYPE_OPTIONS,
    LIENHOLDER_HOLDER_PLACEHOLDER,
    CoverageFormState,
    HolderFormState,
    InsuredFormState,
)
from views.coi.gmail_draft_ui import (
    gmail_connect_url as _gmail_connect_url,
    gmail_credentials_for_current_user as _gmail_credentials_for_current_user,
    render_gmail_connect_prompt as _render_gmail_connect_prompt,
    render_gmail_sidebar_section,
)
from views.coi.holder_ui import (
    _apply_holder_to_session,
    _render_holder_section,
)
from views.coi.page_context import build_create_coi_context
from views.coi.policy_picker import render_coi_policy_picker
from views.coi.preview_ui import (
    _generate_coi_preview_pdf,
    _get_or_generate_single_coi_pdf,
    _record_gmail_draft_event,
    _render_generated_coi_actions,
    _render_generated_coi_actions_fragment,
    _render_single_preview_panel,
    _single_coi_draft_matches,
)

GMAIL_COMPOSE_URL_WARNING = (
    "Gmail opens without the PDF attached — download the COI first, then attach it manually before sending."
)


def _reset_coi_holder_session():
    for k in (
        "h_name",
        "h_addr",
        "h_city",
        "h_state",
        "h_zip",
        "h_email",
        "selected_coi_company",
    ):
        if k in st.session_state:
            del st.session_state[k]


def _build_gmail_compose_url(
    insured_name: str,
    recipient_email: str | None = None,
) -> str:
    """Build a Gmail compose URL with COI subject/body and optional recipient."""
    return workflow_build_gmail_compose_url(insured_name, recipient_email)


def _render_gmail_compose_link(label: str, url: str) -> None:
    """Render Gmail compose action using Streamlit button styling."""
    st.link_button(label, url)


def _build_default_desc(coi_workflow: COIWorkflowService, p, coi_type, selected_vehicle_objs, holder_name):
    """Build the default Operations Description for a given COI type."""
    return coi_workflow.default_description(p, coi_type, selected_vehicle_objs, holder_name)


def _default_gl_limits_choice(policy) -> str:
    """Pick default Limits preset from resolved coverage limits."""
    limits = format_policy_limits(resolve_policy_limits(policy))
    parts = [
        limits.get("general_liability_limit") or "",
        limits.get("liability_limit") or "",
    ]
    blob = " ".join(parts).lower()
    compact = re.sub(r"[\s,$]", "", blob)
    if "2000000" in compact or re.search(r"\b2m\b", blob):
        return GL_LIMITS_OPTION_2M
    if "1000000" in compact or re.search(r"\b1m\b", blob):
        return GL_LIMITS_OPTION_1M
    return GL_LIMITS_DEFAULT


def _resolve_gl_limits(choice: str, custom_values: dict | None = None) -> dict:
    """Map Limits preset or Custom widget values to generator payload keys."""
    if choice == "Custom":
        resolved = {"gl_limits_preset": "Custom"}
        for _key, payload_key, _label, _default in GL_CUSTOM_FIELD_SPECS:
            resolved[payload_key] = (custom_values or {}).get(payload_key, "")
        return resolved
    agg = GL_PRESET_AGGREGATE[choice]
    return {
        "gl_limits_preset": choice,
        "gl_occurrence_limit": GL_OCCURRENCE_PRESET,
        "gl_fire_damage_limit": GL_FIRE_DEFAULT,
        "gl_med_exp_limit": GL_MED_DEFAULT,
        "gl_personal_adv_limit": GL_OCCURRENCE_PRESET,
        "gl_general_aggregate": agg,
        "gl_products_aggregate": agg,
    }


def _gl_custom_default(base_p_data: dict, payload_key: str, fallback: str) -> str:
    return _money_display(base_p_data.get(payload_key), default=fallback) or fallback


def _clean_coi_text(value) -> str:
    text = str(value or "").replace("\u200b", "").strip()
    if text.lower() in {"", "null", "none", "n/a", "nan", "-"}:
        return ""
    return text


def _has_meaningful_limit(value) -> bool:
    text = _clean_coi_text(value)
    return bool(text and re.search(r"\d", text))


def _money_display(value, default: str = "") -> str:
    text = _clean_coi_text(value) or default
    if not text:
        return ""
    formatted = format_limit_for_pdf(text)
    return formatted or text


def _coverage_default(flag_value, *evidence_values) -> bool:
    if flag_value is not None:
        return bool(flag_value)
    return any(_has_meaningful_limit(v) for v in evidence_values)


def _validate_coi_generation(p_data: dict, h_data: dict, coi_type: str, selected_vehicle_objs) -> tuple[list[str], list[str]]:
    return workflow_validate_coi_generation(p_data, h_data, coi_type, selected_vehicle_objs)


def _sync_policy_change(p) -> None:
    prev_id = st.session_state.get("coi_last_policy_id")
    if prev_id is not None and prev_id != p.id:
        _reset_coi_holder_session()
        for suffix in (
            "coi_desc_area_",
            "coi_desc_bulk_",
            "coi_type_",
            "coi_lien_vehicles_",
            "coi_desc_state_",
            "coi_desc_state_bulk_",
            "coi_gl_limits_",
            "coi_auto_limit_",
            "coi_cargo_limit_",
            "coi_cargo_ded_",
            "coi_comp_ded_",
            "coi_coll_ded_",
        ):
            old_key = f"{suffix}{prev_id}"
            if old_key in st.session_state:
                del st.session_state[old_key]
        for field_key, _, _, _ in GL_CUSTOM_FIELD_SPECS:
            old_custom = f"coi_gl_custom_{field_key}_{prev_id}"
            if old_custom in st.session_state:
                del st.session_state[old_custom]
        for field_name in _insured_widget_keys(prev_id).values():
            st.session_state.pop(field_name, None)
    st.session_state["coi_last_policy_id"] = p.id


def _insured_widget_keys(policy_id: int) -> dict[str, str]:
    return {
        "name": f"coi_insured_name_{policy_id}",
        "addr": f"coi_insured_addr_{policy_id}",
        "city": f"coi_insured_city_{policy_id}",
        "state": f"coi_insured_state_{policy_id}",
        "zip": f"coi_insured_zip_{policy_id}",
        "naic": f"coi_insured_naic_{policy_id}",
        "insurer": f"coi_insured_insurer_{policy_id}",
    }


def _insured_default_values(p, base_p_data: dict, keys: dict[str, str]) -> dict[str, str]:
    return {
        keys["name"]: p.insured_name or "",
        keys["addr"]: p.insured_address or "",
        keys["city"]: p.insured_city or "",
        keys["state"]: p.insured_state_code or "",
        keys["zip"]: p.insured_zip or "",
        keys["naic"]: resolve_naic_number(
            explicit_naic=p.naic_number,
            carrier_name=p.carrier_name,
            underwriter_name=getattr(p, "underwriter_name", None),
        )
        or "",
        keys["insurer"]: base_p_data.get("carrier_name") or "",
    }


def _ensure_insured_widgets(p, base_p_data: dict, keys: dict[str, str]) -> None:
    for widget_key, default_value in _insured_default_values(p, base_p_data, keys).items():
        if widget_key not in st.session_state:
            st.session_state[widget_key] = default_value


def _apply_insured_defaults(p, base_p_data: dict, keys: dict[str, str]) -> None:
    for widget_key, default_value in _insured_default_values(p, base_p_data, keys).items():
        st.session_state[widget_key] = default_value


def _policy_reset_button(*, key: str, help_text: str = "Reset from policy") -> bool:
    return st.button(
        "",
        key=key,
        help=help_text,
        type="tertiary",
        icon=":material/restore:",
        use_container_width=False,
    )


def _render_section_heading(
    title: str,
    *,
    reset_key: str | None = None,
    use_subheader: bool = True,
) -> bool:
    if not reset_key:
        if use_subheader:
            st.subheader(title)
        else:
            st.markdown(f"**{title}**")
        return False

    title_col, reset_col = st.columns([1, 0.04], gap="small", vertical_alignment="center")
    with title_col:
        if use_subheader:
            st.subheader(title)
        else:
            st.markdown(f"**{title}**")
    with reset_col:
        return _policy_reset_button(key=reset_key)
    return False


def _read_insured_form_state(keys: dict[str, str]) -> InsuredFormState:
    return InsuredFormState(
        i_name=st.session_state.get(keys["name"], ""),
        i_addr=st.session_state.get(keys["addr"], ""),
        i_city=st.session_state.get(keys["city"], ""),
        i_state=st.session_state.get(keys["state"], ""),
        i_zip=st.session_state.get(keys["zip"], ""),
        i_naic=st.session_state.get(keys["naic"], ""),
        i_insurer_name=st.session_state.get(keys["insurer"], ""),
    )


def _render_insured_fields(keys: dict[str, str]) -> None:
    ic1, ic2 = st.columns(2)
    with ic1:
        st.text_input("Insured Name", key=keys["name"])
        st.text_input("Insured Address", key=keys["addr"])
        st.text_input("Insured City", key=keys["city"])
    with ic2:
        st.text_input("Insured State", key=keys["state"])
        st.text_input("Insured Zip", key=keys["zip"])
        st.text_input("Insurer NAIC #", key=keys["naic"])
        st.text_input(
            "Insurer Legal Name",
            key=keys["insurer"],
            help="Uses underwriter/legal entity when available; carrier brand remains searchable in the database.",
        )


def _render_insured_section(p, base_p_data: dict) -> InsuredFormState:
    keys = _insured_widget_keys(p.id)
    _ensure_insured_widgets(p, base_p_data, keys)

    if _render_section_heading("Insured Details", reset_key=f"reset_insured_{p.id}"):
        _apply_insured_defaults(p, base_p_data, keys)
        st.rerun()

    _render_insured_fields(keys)
    return _read_insured_form_state(keys)


def _render_desc_font_control(font_key: str) -> int:
    if font_key not in st.session_state or int(st.session_state[font_key]) < 6:
        st.session_state[font_key] = 8
    return st.select_slider(
        "Description font size (pt)",
        options=[6, 7, 8, 9, 10],
        key=font_key,
    )


def _render_operations_description(
    *,
    p,
    coi_workflow: COIWorkflowService,
    coi_type: str,
    selected_vehicle_objs: list[Any],
    desc_key: str,
    desc_state_key: str,
    holder_name: str,
    label: str,
    reset_key: str,
) -> str:
    current_desc_state = (
        coi_type,
        tuple(v.id for v in selected_vehicle_objs),
        holder_name or "",
    )
    if (
        desc_key not in st.session_state
        or st.session_state.get(desc_state_key) != current_desc_state
    ):
        st.session_state[desc_key] = _build_default_desc(
            coi_workflow,
            p,
            coi_type,
            selected_vehicle_objs,
            holder_name,
        )
        st.session_state[desc_state_key] = current_desc_state

    if _render_section_heading(label, reset_key=reset_key, use_subheader=False):
        st.session_state[desc_key] = _build_default_desc(
            coi_workflow,
            p,
            coi_type,
            selected_vehicle_objs,
            holder_name,
        )
        st.session_state[desc_state_key] = current_desc_state
        st.rerun()

    return st.text_area(
        label,
        height=150,
        key=desc_key,
        label_visibility="collapsed",
    )


def _render_coi_mode_toggle() -> bool:
    mode = st.segmented_control(
        "Mode",
        options=["Single", "Bulk"],
        default="Single",
        key="coi_generation_mode",
        help="Single mode shows a live PDF preview. Bulk generates a ZIP for many holders.",
    )
    return mode == "Bulk"


def _render_operations_section(
    *,
    p,
    coi_workflow: COIWorkflowService,
    coi_type: str,
    selected_vehicle_objs: list[Any],
    bulk_mode: bool,
    holder_name: str = "",
) -> tuple[str, int]:
    if bulk_mode:
        desc_key = f"coi_desc_bulk_{p.id}"
        desc_state_key = f"coi_desc_state_bulk_{p.id}"
        label = "Operations Description (applied to all)"
        reset_key = f"reset_desc_bulk_{p.id}"
        font_key = "bulk_desc_font"
        effective_holder_name = ""
    else:
        desc_key = f"coi_desc_area_{p.id}"
        desc_state_key = f"coi_desc_state_{p.id}"
        label = "Operations Description"
        reset_key = f"reset_desc_{p.id}"
        font_key = "single_desc_font"
        effective_holder_name = holder_name

    h_desc = _render_operations_description(
        p=p,
        coi_workflow=coi_workflow,
        coi_type=coi_type,
        selected_vehicle_objs=selected_vehicle_objs,
        desc_key=desc_key,
        desc_state_key=desc_state_key,
        holder_name=effective_holder_name,
        label=label,
        reset_key=reset_key,
    )
    h_desc_font_size = _render_desc_font_control(font_key)
    return h_desc, h_desc_font_size


def _attach_operations_to_holder(
    holder: HolderFormState,
    *,
    p,
    coi_workflow: COIWorkflowService,
    bulk_mode: bool,
) -> HolderFormState:
    holder_name = "" if bulk_mode else st.session_state.get("h_name", "")
    holder.h_desc, holder.h_desc_font_size = _render_operations_section(
        p=p,
        coi_workflow=coi_workflow,
        coi_type=holder.coi_type,
        selected_vehicle_objs=holder.selected_vehicle_objs,
        bulk_mode=bulk_mode,
        holder_name=holder_name,
    )
    return holder


def _render_coverages_section(
    *,
    p,
    base_p_data: dict,
    coi_type: str,
) -> CoverageFormState:
    st.subheader("Coverages to Include")
    gc1, gc2, gc3 = st.columns(3)
    gl_limits_choice = GL_LIMITS_DEFAULT
    gl_custom_values: dict[str, str] = {}
    auto_limit = ""
    cargo_limit = ""
    cargo_deductible = _money_display(base_p_data.get("cargo_deductible"), default="1000")
    comp_deductible = _money_display(base_p_data.get("comp_deductible"))
    coll_deductible = _money_display(base_p_data.get("coll_deductible"))

    with gc1:
        ui_has_gl = st.checkbox(
            "General Liability",
            value=_coverage_default(p.has_general_liability, base_p_data.get("general_liability_limit")),
        )
        if ui_has_gl:
            gl_limits_key = f"coi_gl_limits_{p.id}"
            if gl_limits_key not in st.session_state:
                default_choice = _default_gl_limits_choice(p)
                st.session_state[gl_limits_key] = (
                    default_choice if default_choice in GL_LIMITS_OPTIONS else "Custom"
                )
            gl_limits_choice = st.selectbox(
                "Limits",
                options=GL_LIMITS_OPTIONS,
                key=gl_limits_key,
            )
            if gl_limits_choice == "Custom":
                cc1, cc2 = st.columns(2)
                for idx, (field_key, payload_key, label, fallback) in enumerate(GL_CUSTOM_FIELD_SPECS):
                    col = cc1 if idx % 2 == 0 else cc2
                    custom_key = f"coi_gl_custom_{field_key}_{p.id}"
                    with col:
                        if custom_key not in st.session_state:
                            st.session_state[custom_key] = _gl_custom_default(
                                base_p_data, payload_key, fallback
                            )
                        gl_custom_values[payload_key] = st.text_input(
                            label,
                            key=custom_key,
                        )
    with gc2:
        ui_has_auto = st.checkbox(
            "Automobile Liability",
            value=_coverage_default(p.has_auto_liability, base_p_data.get("liability_limit")),
        )
        if ui_has_auto:
            auto_limit = st.text_input(
                "Auto combined-single limit",
                value=base_p_data.get("liability_limit") or "",
                key=f"coi_auto_limit_{p.id}",
            )
    with gc3:
        cargo_disabled = coi_type == "Lienholder"
        ui_has_cargo = st.checkbox(
            "Motor Truck Cargo",
            value=_has_meaningful_limit(base_p_data.get("cargo_limit")) and not cargo_disabled,
            disabled=cargo_disabled,
            help=(
                "Disabled for Lienholder COIs — the Other Policy box is reused for Comp/Coll deductibles."
                if cargo_disabled
                else None
            ),
        )
        if ui_has_cargo and not cargo_disabled:
            cargo_limit = st.text_input(
                "Cargo limit",
                value=_money_display(base_p_data.get("cargo_limit")),
                key=f"coi_cargo_limit_{p.id}",
            )
            cargo_deductible = st.text_input(
                "Cargo deductible",
                value=cargo_deductible,
                key=f"coi_cargo_ded_{p.id}",
            )
        if coi_type == "Lienholder":
            comp_deductible = st.text_input(
                "Comp deductible",
                value=comp_deductible,
                key=f"coi_comp_ded_{p.id}",
            )
            coll_deductible = st.text_input(
                "Collision deductible",
                value=coll_deductible,
                key=f"coi_coll_ded_{p.id}",
            )

    return CoverageFormState(
        ui_has_gl=ui_has_gl,
        gl_limits_choice=gl_limits_choice,
        gl_custom_values=gl_custom_values,
        ui_has_auto=ui_has_auto,
        auto_limit=auto_limit,
        ui_has_cargo=ui_has_cargo,
        cargo_limit=cargo_limit,
        cargo_deductible=cargo_deductible,
        comp_deductible=comp_deductible,
        coll_deductible=coll_deductible,
    )


def _build_p_data(
    *,
    p,
    coi_workflow: COIWorkflowService,
    insured: InsuredFormState,
    coverage: CoverageFormState,
    coi_type: str,
) -> dict:
    gl_limits = (
        _resolve_gl_limits(coverage.gl_limits_choice, coverage.gl_custom_values)
        if coverage.ui_has_gl
        else {}
    )
    overrides = {
        "carrier_name": insured.i_insurer_name,
        "naic_number": insured.i_naic,
        "liability_limit": coverage.auto_limit if coverage.ui_has_auto else "",
        **gl_limits,
        "cargo_limit": coverage.cargo_limit if (coverage.ui_has_cargo and coi_type != "Lienholder") else "",
        "cargo_deductible": coverage.cargo_deductible,
        "comp_deductible": coverage.comp_deductible,
        "coll_deductible": coverage.coll_deductible,
        "has_general_liability": coverage.ui_has_gl,
        "has_auto_liability": coverage.ui_has_auto,
        "has_cargo": coverage.ui_has_cargo and coi_type != "Lienholder",
        "coi_type": coi_type,
        "insured_name": insured.i_name,
        "insured_address": insured.i_addr,
        "insured_city": insured.i_city,
        "insured_state_code": insured.i_state,
        "insured_zip": insured.i_zip,
    }
    return coi_workflow.build_generation_payload(p, overrides)


def _build_single_holder_data(holder: HolderFormState) -> dict:
    final_desc = (holder.h_desc or "").replace(
        LIENHOLDER_HOLDER_PLACEHOLDER, holder.h_name or ""
    )
    return {
        "name": holder.h_name,
        "address": holder.h_addr,
        "city": holder.h_city,
        "state": holder.h_state,
        "zip": holder.h_zip,
        "description": final_desc,
    }


def page_create_coi(app_runtime):
    st.title("Create COI")
    st.markdown("Generate a Certificate of Insurance using data from an existing policy.")

    session = get_session(st.session_state.db_engine)
    actor = current_audit_actor(st.session_state)
    ctx = build_create_coi_context(app_runtime, session, actor=actor)
    coi_workflow = ctx.coi_workflow
    policy_queries = ctx.policy_queries

    cleanup_key = "coi_draft_retention_cleanup_date"
    cleanup_today = time.strftime("%Y-%m-%d")
    if st.session_state.get(cleanup_key) != cleanup_today:
        coi_workflow.purge_expired_drafts()
        st.session_state[cleanup_key] = cleanup_today

    try:
        picked = render_coi_policy_picker(
            policy_queries,
            st.session_state,
            mode_toggle=_render_coi_mode_toggle,
        )
        if picked is None:
            return

        p = picked.policy
        bulk_mode = picked.bulk_mode
        _sync_policy_change(p)
        base_p_data = coi_workflow.build_generation_payload(p)

        _render_gmail_connect_prompt(ctx.services)
        if st.session_state.pop("gmail_oauth_success", False):
            st.success("Google account connected. You can email COIs now.")
        oauth_error = st.session_state.pop("gmail_oauth_error", None)
        if oauth_error:
            st.error(oauth_error)

        if bulk_mode:
            form_col, preview_col = st.columns(2, gap="large")
            with form_col:
                holder = _render_holder_section(
                    ctx=ctx,
                    p=p,
                    coi_workflow=coi_workflow,
                    bulk_mode=True,
                )
                st.divider()
                insured = _render_insured_section(p, base_p_data)
                holder = _attach_operations_to_holder(
                    holder,
                    p=p,
                    coi_workflow=coi_workflow,
                    bulk_mode=True,
                )
                st.divider()
                coverage = _render_coverages_section(
                    p=p,
                    base_p_data=base_p_data,
                    coi_type=holder.coi_type,
                )
                p_data = _build_p_data(
                    p=p,
                    coi_workflow=coi_workflow,
                    insured=insured,
                    coverage=coverage,
                    coi_type=holder.coi_type,
                )
                _render_bulk_generation(
                    ctx=ctx,
                    p=p,
                    coi_workflow=coi_workflow,
                    holder=holder,
                    insured=insured,
                    p_data=p_data,
                    coi_type=holder.coi_type,
                )

            selected_companies = holder.selected_companies or []
            preview_errors: list[str] = []
            preview_warnings: list[str] = []
            preview_pdf: bytes | None = None
            preview_filename: str | None = None
            preview_generation_error: str | None = None
            preview_holder_name = ""
            preview_note: str | None = None

            if selected_companies:
                first_company = selected_companies[0]
                comp_data = st.session_state.coi_companies.get(first_company, {})
                preview_holder_name = comp_data.get("name", first_company)
                preview_note = (
                    f"Showing the first selected holder ({preview_holder_name}). "
                    f"{len(selected_companies)} total selected."
                )
                h_data = _build_bulk_holder_data(comp_data, holder)
                preview_errors, preview_warnings = _validate_coi_generation(
                    p_data,
                    h_data,
                    holder.coi_type,
                    holder.selected_vehicle_objs,
                )
                if not preview_errors:
                    preview_pdf, preview_filename, preview_generation_error = _generate_coi_preview_pdf(
                        p_data=p_data,
                        h_data=h_data,
                        desc_font_size=holder.h_desc_font_size,
                        insured_name=insured.i_name,
                        holder_name=preview_holder_name,
                        coi_workflow=coi_workflow,
                        delivery=ctx.delivery,
                        policy_id=p.id,
                        coi_type=holder.coi_type,
                        selected_vehicle_count=len(holder.selected_vehicle_objs),
                    )

            with preview_col:
                _render_single_preview_panel(
                    ctx=ctx,
                    policy_id=p.id,
                    insured_name=insured.i_name,
                    recipient_email="",
                    holder_name=preview_holder_name,
                    errors=preview_errors,
                    warnings=preview_warnings,
                    pdf=preview_pdf,
                    filename=preview_filename,
                    generation_error=preview_generation_error,
                    show_deliver_actions=False,
                    preview_note=preview_note,
                )
            return

        form_col, preview_col = st.columns(2, gap="large")
        with form_col:
            holder = _render_holder_section(
                ctx=ctx,
                p=p,
                coi_workflow=coi_workflow,
                bulk_mode=False,
            )
            st.divider()
            insured = _render_insured_section(p, base_p_data)
            holder = _attach_operations_to_holder(
                holder,
                p=p,
                coi_workflow=coi_workflow,
                bulk_mode=False,
            )
            st.divider()
            coverage = _render_coverages_section(
                p=p,
                base_p_data=base_p_data,
                coi_type=holder.coi_type,
            )

        p_data = _build_p_data(
            p=p,
            coi_workflow=coi_workflow,
            insured=insured,
            coverage=coverage,
            coi_type=holder.coi_type,
        )
        h_data = _build_single_holder_data(holder)
        errors, warnings = _validate_coi_generation(
            p_data, h_data, holder.coi_type, holder.selected_vehicle_objs
        )

        pdf: bytes | None = None
        filename: str | None = None
        generation_error: str | None = None
        if not errors:
            pdf, filename, generation_error = _generate_coi_preview_pdf(
                p_data=p_data,
                h_data=h_data,
                desc_font_size=holder.h_desc_font_size,
                insured_name=insured.i_name,
                holder_name=holder.h_name,
                coi_workflow=coi_workflow,
                delivery=ctx.delivery,
                policy_id=p.id,
                coi_type=holder.coi_type,
                selected_vehicle_count=len(holder.selected_vehicle_objs),
            )

        with preview_col:
            _render_single_preview_panel(
                ctx=ctx,
                policy_id=p.id,
                insured_name=insured.i_name,
                recipient_email=holder.h_email,
                holder_name=holder.h_name,
                errors=errors,
                warnings=warnings,
                pdf=pdf,
                filename=filename,
                generation_error=generation_error,
            )
    finally:
        session.close()
