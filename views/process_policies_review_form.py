"""Review form column UI for Process Policies.

HTMX is the product review path. Streamlit calls the same application helpers
and must not grow new review logic here.
"""

from __future__ import annotations

import copy

import pandas as pd
import streamlit as st

from core.audit import current_audit_actor
from core.application.identity_service import ReviewIdentityDecision
from core.application.policy_collection_edits import parse_named_collections, records_to_form_items
from core.application.policy_review import PolicyReviewPreview, ReviewSaveCommand
from core.constants import INTEREST_TYPES, VEHICLE_TYPES, VIN_REGEX
from core.coverage_ontology import COVERAGE_REGISTRY
from core.collection_compare import normalize_nullish_value
from core.customer_resolver import CustomerResolver
from core.database import Customer, get_session
from core.insured_entity import is_organization_name
from core.policy_limits import (
    format_policy_limits,
    has_general_liability_from_flat,
    overlay_coi_policy_row,
    resolve_limits_from_coverages,
)
from utils.naic_utils import resolve_review_naic
from utils.vehicle_utils import normalize_vin, sanitize_vehicle_editor_rows
from views.process_policies_endorsement import render_endorsement_review
from views.process_policies_review import _carrier_display, _review_button_labels, get_source_help
from views.process_policies_review_duplicate import _render_duplicate_preview
from views.process_policies_review_relationships import render_related_policy
from views.process_policy_limit_fields import render_limit_fields


def _registry_display_name(coverage_code: str | None) -> str | None:
    if not coverage_code:
        return None
    entry = COVERAGE_REGISTRY.get(coverage_code)
    if not entry:
        return None
    return entry.get("display_name")


def _coverage_type_label(coverage: dict) -> str | None:
    """Best-effort Coverage Type label for the review data_editor."""
    label = coverage.get("display_name") or coverage.get("type")
    if label:
        return str(label)
    return _registry_display_name(coverage.get("coverage_code"))


def _coverage_editor_rows(coverages: list) -> list[dict]:
    rows = []
    for c in coverages or []:
        if not isinstance(c, dict):
            continue
        limits = c.get("limits") if isinstance(c.get("limits"), dict) else {}
        rows.append(
            {
                "type": normalize_nullish_value(_coverage_type_label(c)),
                "coverage_code": normalize_nullish_value(c.get("coverage_code")),
                "vehicle_vin": normalize_nullish_value(c.get("vehicle_vin")),
                "per_occurrence": normalize_nullish_value(limits.get("per_occurrence")),
                "aggregate": normalize_nullish_value(limits.get("aggregate")),
                "combined_single_limit": normalize_nullish_value(limits.get("combined_single_limit")),
                "deductible": normalize_nullish_value(
                    c.get("deductible") if c.get("deductible") is not None else limits.get("deductible")
                ),
            }
        )
    return rows


def _merge_flat_has_flags(
    limit_display: dict,
    policy: dict,
    classification: dict | None = None,
) -> dict:
    """OR flat-derived has_* flags into limit_display without clearing True."""
    classification = classification or {}
    out = dict(limit_display)
    if has_general_liability_from_flat(policy):
        out["has_general_liability"] = True
    if (
        str(policy.get("liability_limit") or "").strip()
        or "auto"
        in str(
            policy.get("policy_type") or classification.get("policy_type") or ""
        ).lower()
    ):
        out["has_auto_liability"] = True
    if str(policy.get("reefer_limit") or "").strip():
        out["has_reefer"] = True
    if str(policy.get("cargo_limit") or "").strip():
        out["has_cargo"] = True
    return out


def _vin_physical_damage_deductibles_vary(coverages: list) -> bool:
    """True when VIN-scoped COMP or COLL deductibles are not all equal."""
    by_code: dict[str, set[int]] = {"COMP": set(), "COLL": set()}
    for cov in coverages or []:
        if not isinstance(cov, dict):
            continue
        code = cov.get("coverage_code")
        if code not in by_code:
            continue
        if not normalize_vin(cov.get("vehicle_vin")):
            continue
        ded = cov.get("deductible")
        if ded is None:
            continue
        try:
            by_code[code].add(int(ded))
        except (TypeError, ValueError):
            continue
    return any(len(values) > 1 for values in by_code.values())


def _extraction_repair_audit_summary(extraction_audit: dict | None) -> list[str]:
    """Short operator-facing lines for deterministic memo/GL repairs."""
    if not isinstance(extraction_audit, dict):
        return []
    lines: list[str] = []

    def _field_lines(key: str, label: str) -> None:
        rows = extraction_audit.get(key) or []
        if not isinstance(rows, list) or not rows:
            return
        fields = sorted(
            {
                row.get("field")
                for row in rows
                if isinstance(row, dict) and row.get("field")
            }
        )
        if fields:
            lines.append(f"{label}: {', '.join(fields)}")
        else:
            lines.append(f"{label}: {len(rows)} event(s)")

    _field_lines("general_liability_text_limits", "GL text repair")
    _field_lines("memo_cargo_reefer", "Memo cargo/reefer repair")
    phys = extraction_audit.get("memo_physical_damage") or []
    if isinstance(phys, list) and phys:
        vin_count = len(
            {
                row.get("vehicle_vin")
                for row in phys
                if isinstance(row, dict) and row.get("vehicle_vin")
            }
        )
        if vin_count:
            lines.append(f"Memo Comp/Coll schedule: {vin_count} VIN(s)")
        else:
            lines.append(f"Memo Comp/Coll schedule: {len(phys)} event(s)")
    backfilled = extraction_audit.get("backfilled_coverages") or []
    if isinstance(backfilled, list) and backfilled:
        codes = sorted(
            {
                row.get("coverage_code")
                for row in backfilled
                if isinstance(row, dict) and row.get("coverage_code")
            }
        )
        if codes:
            lines.append(f"Flat→coverage synthesize: {', '.join(codes)}")
    return lines


def _vehicle_deductibles_from_coverages(coverages: list) -> dict[str, dict[str, int | None]]:
    """Map VIN -> {comp_deductible, coll_deductible} from VIN-scoped COMP/COLL rows."""
    out: dict[str, dict[str, int | None]] = {}
    for cov in coverages or []:
        if not isinstance(cov, dict):
            continue
        vin = normalize_vin(cov.get("vehicle_vin"))
        code = cov.get("coverage_code")
        if not vin or code not in {"COMP", "COLL"}:
            continue
        slot = out.setdefault(vin, {"comp_deductible": None, "coll_deductible": None})
        ded = cov.get("deductible")
        if code == "COMP":
            slot["comp_deductible"] = ded
        else:
            slot["coll_deductible"] = ded
    return out


def _annotate_vehicles_with_deductibles(vehicles: list, coverages: list) -> list:
    ded_map = _vehicle_deductibles_from_coverages(coverages)
    rows = []
    for vehicle in sanitize_vehicle_editor_rows(vehicles or []):
        row = dict(vehicle)
        vin = normalize_vin(row.get("vin"))
        slot = ded_map.get(vin or "", {})
        row["comp_deductible"] = slot.get("comp_deductible")
        row["coll_deductible"] = slot.get("coll_deductible")
        rows.append(row)
    return rows


def _merge_vehicle_deductible_edits(
    vehicles: list,
    coverages: list,
) -> list:
    """Upsert VIN-scoped COMP/COLL rows from vehicle editor deductible columns."""
    merged = [dict(c) for c in (coverages or []) if isinstance(c, dict)]
    by_key = {
        (c.get("coverage_code"), normalize_vin(c.get("vehicle_vin"))): idx
        for idx, c in enumerate(merged)
        if c.get("coverage_code") in {"COMP", "COLL"} and normalize_vin(c.get("vehicle_vin"))
    }
    for vehicle in vehicles or []:
        if not isinstance(vehicle, dict):
            continue
        vin = normalize_vin(vehicle.get("vin"))
        if not vin:
            continue
        for code, field in (("COMP", "comp_deductible"), ("COLL", "coll_deductible")):
            raw = normalize_nullish_value(vehicle.get(field))
            if raw is None:
                continue
            try:
                ded = int(raw)
            except (TypeError, ValueError):
                continue
            key = (code, vin)
            if key in by_key:
                merged[by_key[key]]["deductible"] = ded
                continue
            merged.append({
                "coverage_code": code,
                "family": "physical_damage",
                "limit_structure": "deductible_only",
                "limits": {},
                "deductible": ded,
                "vehicle_vin": vin,
                "display_name": "Comprehensive" if code == "COMP" else "Collision",
            })
            by_key[key] = len(merged) - 1
    return merged


def _dataframe_to_record_list(df: pd.DataFrame) -> list:
    if df is None or df.empty:
        return []
    out = []
    for rec in df.to_dict("records"):
        row = {}
        for k, v in rec.items():
            row[k] = normalize_nullish_value(v)
        out.append(row)
    return out


def _normalized_collection_records(kind: str, records: list) -> list:
    items = records_to_form_items(kind, records)
    parsed = parse_named_collections(items, kinds=(kind,))[kind]
    if parsed.errors or parsed.collection_error:
        return records
    return parsed.normalized


def _coverages_from_editor_rows(c_data: list, edited_c: pd.DataFrame) -> list:
    """Rebuild extraction-style coverage dicts from the flat review data_editor rows."""
    if edited_c is None or edited_c.empty:
        return []
    rows = edited_c.to_dict("records")
    out = []
    for idx, row in enumerate(rows):
        code = normalize_nullish_value(row.get("coverage_code"))
        code = (str(code).strip() if code is not None else "") or None
        t = normalize_nullish_value(row.get("type"))
        t = (str(t).strip() if t is not None else "") or None
        if not t and code:
            t = _registry_display_name(code) or code
        if not t and not code:
            continue
        orig = c_data[idx] if idx < len(c_data) and isinstance(c_data[idx], dict) else {}
        limits = {
            key: normalize_nullish_value(value)
            for key, value in (orig.get("limits") or {}).items()
            if normalize_nullish_value(value) is not None
        }
        for k in ("per_occurrence", "aggregate", "combined_single_limit", "deductible"):
            v = normalize_nullish_value(row.get(k))
            if v is not None:
                limits[k] = v
            else:
                # A blank editor cell preserves a blank source field and clears a populated one.
                limits.pop(k, None)
        item = {
            key: normalize_nullish_value(value)
            for key, value in orig.items()
            if key not in ("limits", "display_name", "type")
            and normalize_nullish_value(value) is not None
        }
        item["display_name"] = t
        item["type"] = t
        if code:
            item["coverage_code"] = code
        else:
            item.pop("coverage_code", None)
        vehicle_vin = normalize_nullish_value(row.get("vehicle_vin"))
        if vehicle_vin is not None:
            item["vehicle_vin"] = str(vehicle_vin).strip() or None
            if item["vehicle_vin"] is None:
                item.pop("vehicle_vin", None)
        else:
            item.pop("vehicle_vin", None)
        item["limits"] = limits
        deductible = normalize_nullish_value(row.get("deductible"))
        if deductible is not None:
            item["deductible"] = deductible
        else:
            item.pop("deductible", None)
            item["limits"].pop("deductible", None)
        out.append(item)
    return out


def _build_confidence_map(policy_payload: dict, fallback_map: dict | None = None) -> dict[str, str]:
    confidence_map: dict[str, str] = {}
    source_map = fallback_map if isinstance(fallback_map, dict) else {}
    for key, value in source_map.items():
        if value in {"high", "medium", "low"}:
            confidence_map[str(key)] = value
    if isinstance(policy_payload, dict):
        for key, value in policy_payload.items():
            if not key.endswith("_confidence"):
                continue
            base_key = key[:-11]
            if value in {"high", "medium", "low"}:
                confidence_map[base_key] = value
    return confidence_map


def _confidence_label(base_label: str, field_name: str, confidence_map: dict[str, str]) -> str:
    conf = confidence_map.get(field_name, "high")
    if conf == "low":
        return f"⚠️ {base_label}"
    if conf == "medium":
        return f"◐ {base_label}"
    return base_label


def render_review_form_column(app_runtime, current_item, fname) -> None:
    p = current_item['data'].get('policy', {})
    classification = current_item['data'].get('classification', {})
    document_type = (
        current_item['data'].get('document_type')
        or classification.get('document_type')
        or "unknown"
    )
    is_extractable = current_item['data'].get('extractable', True)

    if not is_extractable:
        st.error(current_item['data'].get('message', "This document type is not extractable yet."))
        st.info(f"Document type detected: `{document_type}`")
        if st.button("Skip This Document", key=f"skip_non_extractable_{fname}", type="primary"):
            st.session_state["review_queue"].pop(0)
            st.rerun()
        st.stop()

    if document_type == "endorsement":
        render_endorsement_review(app_runtime, current_item, classification, fname)

    # Alerts stay above section tabs so they are always visible.
    if document_type == "renewal_declarations":
        st.info("Renewal declarations detected. Review effective/expiration dates carefully before saving.")
    if document_type in ("certificate_of_insurance", "memorandum"):
        st.info("COI/Memorandum detected: vehicle and driver schedules are extracted when present.")

    coi_summary = current_item["data"].get("coi_summary") or {}
    coi_policies = coi_summary.get("policies") or []
    if coi_policies:
        st.markdown("##### COI Policies Detected")
        list_rows = []
        for idx, row in enumerate(coi_policies):
            if not isinstance(row, dict):
                continue
            list_rows.append(
                {
                    "index": idx,
                    "policy_type": row.get("policy_type"),
                    "carrier_name": _carrier_display(
                        row.get("carrier_name"),
                        row.get("underwriter_name"),
                    ),
                    "underwriter_name": row.get("underwriter_name"),
                    "policy_number": row.get("policy_number"),
                    "effective_date": row.get("effective_date"),
                    "expiration_date": row.get("expiration_date"),
                }
            )
        if list_rows:
            st.dataframe(pd.DataFrame(list_rows), hide_index=True, width='stretch')
            selected_policy_idx = st.selectbox(
                "Select COI policy row to review",
                options=list(range(len(list_rows))),
                format_func=lambda i: f"{list_rows[i].get('policy_number') or 'no_policy_number'} ({list_rows[i].get('carrier_name') or 'unknown_carrier'})",
                key=f"coi_policy_pick_{fname}",
            )
            selected_row = coi_policies[selected_policy_idx] if selected_policy_idx < len(coi_policies) else {}
            p = overlay_coi_policy_row(p, selected_row)

    variant_status = current_item["data"].get("variant_status")
    if variant_status == "new_carrier":
        st.warning(
            "⚠️ **New carrier layout detected.** After saving, consider generating a golden file for regression testing."
        )
    elif variant_status == "new_layout_variant":
        st.info(
            "ℹ️ **New layout variant of known carrier.** Verify fields carefully — this format hasn't been extracted before."
        )
    elif variant_status == "new_policy_type_variant":
        st.info(
            "ℹ️ **New policy type for this carrier.** Verify fields carefully."
        )

    confidence_map = _build_confidence_map(
        p,
        p.get("field_confidences")
        or current_item["data"].get("field_confidences")
        or current_item["data"].get("policy", {}).get("field_confidences"),
    )
    low_fields = [k for k, v in confidence_map.items() if v == "low"]
    medium_fields = [k for k, v in confidence_map.items() if v == "medium"]
    if low_fields:
        st.markdown(
            "<div style='background-color:#fff7d6;padding:8px 10px;border-radius:6px;border:1px solid #f0d77a;'>"
            "⚠️ <b>Low-confidence fields detected.</b> Please verify highlighted values before saving."
            "</div>",
            unsafe_allow_html=True,
        )
    elif medium_fields:
        st.caption("◐ Some fields are medium confidence. Verify if ambiguous.")

    tab_overview, tab_limits, tab_inventory, tab_match = st.tabs(
        ["Overview", "Limits", "Inventory", "Match"]
    )

    with tab_overview:
        st.caption("Policy identity, dates, premium, and insured.")
        c1, c2 = st.columns(2)

        locs = current_item["data"].get("field_evidence") or {}

        r_carrier = c1.text_input(_confidence_label("Carrier (Brand)", "carrier_name", confidence_map), value=p.get('carrier_name', ''), help=get_source_help("carrier_name", locs))
        r_underwriter = c2.text_input("Underwriter (Legal Entity)", value=p.get("underwriter_name", ""))
        r_pol_num = c2.text_input(_confidence_label("Policy Number", "policy_number", confidence_map), value=p.get('policy_number', ''), help=get_source_help("policy_number", locs))

        cc1, cc2 = st.columns(2)
        cc1.text_input("Policy Type", value=classification.get('policy_type', ''), disabled=True)
        cc2.text_input("Confidence", value=classification.get('confidence', ''), disabled=True)

        c3, c4 = st.columns(2)

        current_naic, naic_warning = resolve_review_naic(p)

        locs = current_item["data"].get("field_evidence") or {}

        r_naic = c3.text_input("NAIC Code", value=current_naic)
        if naic_warning:
            c3.warning(naic_warning)

        prem_help = get_source_help("premium", locs)
        premium_audit = (
            (current_item["data"].get("audits") or {}).get("premium")
            or {}
        )

        prem_label = _confidence_label("Premium", "premium", confidence_map)
        audit_flag = premium_audit.get("flag")
        if audit_flag == "PLAUSIBLE":
            prem_label += " ✅"
        elif audit_flag in {"POSSIBLE_INSTALLMENT", "UNUSUALLY_HIGH"}:
            prem_label += " ⚠️"

        r_premium = c3.text_input(prem_label, value=p.get('premium', ''), help=prem_help)

        if audit_flag == "PLAUSIBLE":
            st.success(
                f"Premium audit: PLAUSIBLE ({premium_audit.get('per_vehicle', 'n/a')} per vehicle)"
            )
        elif audit_flag in {"POSSIBLE_INSTALLMENT", "UNUSUALLY_HIGH"}:
            st.warning(
                premium_audit.get("reason")
                or f"Premium audit warning: {audit_flag}"
            )
        elif audit_flag in {"MISSING_DATA", "SKIP"}:
            st.caption(
                premium_audit.get("reason")
                or f"Premium audit: {audit_flag}"
            )
        r_eff = c4.text_input(_confidence_label("Effective Date", "effective_date", confidence_map), value=p.get('effective_date', ''), help=get_source_help("effective_date", locs))
        r_exp = c4.text_input(_confidence_label("Expiration Date", "expiration_date", confidence_map), value=p.get('expiration_date', ''), help=get_source_help("expiration_date", locs))

        st.divider()
        r_ins_name = st.text_input(_confidence_label("Insured Name", "insured_name", confidence_map), value=p.get('insured_name', ''))
        r_ins_addr = st.text_input("Insured Address", value=p.get('insured_address', ''))
        ic1, ic2, ic3 = st.columns(3)
        r_ins_city = ic1.text_input("City", value=p.get('insured_city', ''))
        r_ins_state = ic2.text_input("State", value=p.get('insured_state_code', ''))
        r_ins_zip = ic3.text_input("Zip", value=p.get('insured_zip', ''))

        if document_type == "application":
            st.caption("Applications are bound policy evidence and save as Active.")
            r_status = "Active"
            st.selectbox("Status", ["Active"], disabled=True, key=f"application_status_{fname}")
        else:
            r_status = st.selectbox("Status", ["Active", "Pending", "Quote", "Expired"], index=0)

    with tab_limits:
        st.caption("Flat limits and coverage flags used for COI display.")
        limit_display = format_policy_limits(
            resolve_limits_from_coverages(current_item["data"].get("coverages", []))
        )
        # Prefer explicit flat fields from coi_summary / text repairs when present.
        for flat_key in (
            "cargo_limit",
            "cargo_deductible",
            "reefer_limit",
            "reefer_deductible",
            "gl_occurrence_limit",
            "gl_general_aggregate",
            "gl_products_completed_operations_aggregate",
            "comp_deductible",
            "coll_deductible",
            "um_uim_limit",
            "med_pay_limit",
            "pip_limit",
            "liability_limit",
        ):
            if str(p.get(flat_key) or "").strip() and not str(limit_display.get(flat_key) or "").strip():
                limit_display[flat_key] = p.get(flat_key)
        limit_display = _merge_flat_has_flags(limit_display, p, classification)
        limit_values = render_limit_fields(
            p=p,
            limit_display=limit_display,
            confidence_map=confidence_map,
            confidence_label_fn=_confidence_label,
        )
        r_liab = limit_values["liability_limit"]
        r_cargo = limit_values["cargo_limit"]
        r_cargo_ded = limit_values["cargo_deductible"]
        r_reefer = limit_values["reefer_limit"]
        r_reefer_ded = limit_values["reefer_deductible"]
        r_gl_occurrence = limit_values["gl_occurrence_limit"]
        r_gl_aggregate = limit_values["gl_general_aggregate"]
        r_gl_products = limit_values["gl_products_completed_operations_aggregate"]

        st.markdown("##### Additional Coverages")
        rc1, rc2, rc3, rc4, rc5 = st.columns(5)
        r_um = rc1.text_input("UM/UIM", value=limit_display.get("um_uim_limit") or p.get("um_uim_limit", ""))
        r_med = rc2.text_input("Med Pay", value=limit_display.get("med_pay_limit") or p.get("med_pay_limit", ""))
        r_pip = rc3.text_input("PIP", value=limit_display.get("pip_limit") or p.get("pip_limit", ""))
        r_comp = rc4.text_input("Comp Ded", value=limit_display.get("comp_deductible") or p.get("comp_deductible", ""))
        r_coll = rc5.text_input("Coll Ded", value=limit_display.get("coll_deductible") or p.get("coll_deductible", ""))
        if _vin_physical_damage_deductibles_vary(current_item["data"].get("coverages") or []):
            st.caption(
                "Comp/Coll deductibles vary by VIN — policy fields above are the modal "
                "(most common) values for COI Lienholder; edit per-vehicle amounts on the Vehicles tab."
            )

        st.caption(
            f"Has GL: {'Yes' if limit_display.get('has_general_liability') else 'No'} | "
            f"Has Auto: {'Yes' if limit_display.get('has_auto_liability') else 'No'} | "
            f"Has Cargo: {'Yes' if limit_display.get('has_cargo') else 'No'} | "
            f"Has Reefer: {'Yes' if limit_display.get('has_reefer') else 'No'}"
        )
        repair_lines = _extraction_repair_audit_summary(
            current_item["data"].get("extraction_audit")
        )
        if repair_lines:
            with st.expander("Extraction text repairs (read-only)", expanded=False):
                for line in repair_lines:
                    st.caption(line)

    with tab_inventory:
        st.caption("Editable schedules — vehicles, drivers, coverages, and additional interests.")
        v_data = current_item['data'].get('vehicles') or []
        d_data = current_item['data'].get('drivers') or []
        show_vehicle_tab = len(v_data) > 0
        show_driver_tab = len(d_data) > 0

        inv_tab_defs = []
        if show_vehicle_tab:
            inv_tab_defs.append(("vehicles", "🚙 Vehicles"))
        if show_driver_tab:
            inv_tab_defs.append(("drivers", "👤 Drivers"))
        inv_tab_defs.extend([
            ("coverages", "🛡️ Coverages"),
            ("additional_interests", "🏢 Additional Interests"),
        ])
        inv_tab_views = dict(
            zip([k for k, _ in inv_tab_defs], st.tabs([label for _, label in inv_tab_defs]))
        )

        edited_v = pd.DataFrame(v_data) if show_vehicle_tab else pd.DataFrame()
        edited_d = pd.DataFrame(d_data) if show_driver_tab else pd.DataFrame()

        if show_vehicle_tab:
            with inv_tab_views["vehicles"]:
                v_df = pd.DataFrame(
                    _annotate_vehicles_with_deductibles(
                        v_data,
                        current_item["data"].get("coverages") or [],
                    )
                )
                for col in ["year", "make", "model", "vin", "type", "gvw", "comp_deductible", "coll_deductible"]:
                    if col not in v_df.columns:
                        v_df[col] = None

                edited_v = st.data_editor(
                    v_df,
                    num_rows="dynamic",
                    column_config={
                        "year": st.column_config.NumberColumn("Year", min_value=1900, max_value=2030, format="%d"),
                        "make": st.column_config.TextColumn("Make", required=True),
                        "model": st.column_config.TextColumn("Model"),
                        "vin": st.column_config.TextColumn("VIN", max_chars=17, validate=VIN_REGEX),
                        "type": st.column_config.SelectboxColumn("Type", options=VEHICLE_TYPES),
                        "gvw": st.column_config.NumberColumn("GVW", format="%d"),
                        "comp_deductible": st.column_config.NumberColumn("Comp Ded", format="$%d"),
                        "coll_deductible": st.column_config.NumberColumn("Coll Ded", format="$%d"),
                    },
                    width='stretch',
                    key=f"edt_v_{fname}"
                )

        if show_driver_tab:
            with inv_tab_views["drivers"]:
                d_df = pd.DataFrame(d_data)
                for col in ["full_name", "license_number", "is_excluded"]:
                    if col not in d_df.columns: d_df[col] = None

                edited_d = st.data_editor(
                    d_df,
                    num_rows="dynamic",
                    column_config={
                        "full_name": st.column_config.TextColumn("Driver Name", required=True),
                        "license_number": st.column_config.TextColumn("License #"),
                        "is_excluded": st.column_config.CheckboxColumn("Excluded?", default=False)
                    },
                    width='stretch',
                    key=f"edt_d_{fname}"
                )

        with inv_tab_views["coverages"]:
            c_data = current_item['data'].get('coverages', [])
            c_rows = _coverage_editor_rows(c_data)

            c_df = pd.DataFrame(c_rows)
            if c_df.empty:
                c_df = pd.DataFrame(columns=["type", "coverage_code", "vehicle_vin", "per_occurrence", "aggregate", "combined_single_limit", "deductible"])

            edited_c = st.data_editor(
                c_df,
                num_rows="dynamic",
                column_config={
                    "type": st.column_config.TextColumn("Coverage Type", required=True),
                    "coverage_code": st.column_config.TextColumn("Code"),
                    "vehicle_vin": st.column_config.TextColumn("VIN"),
                    "per_occurrence": st.column_config.NumberColumn("Occ Limit", format="$%d"),
                    "aggregate": st.column_config.NumberColumn("Agg Limit", format="$%d"),
                    "combined_single_limit": st.column_config.NumberColumn("CSL", format="$%d"),
                    "deductible": st.column_config.NumberColumn("Ded", format="$%d"),
                },
                width='stretch',
                key=f"edt_c_{fname}"
            )

        with inv_tab_views["additional_interests"]:
            ai_data = current_item['data'].get('additional_interests', [])
            ai_df = pd.DataFrame(ai_data)
            for col in ["name", "address", "interest_type"]:
                if col not in ai_df.columns: ai_df[col] = None

            edited_ai = st.data_editor(
                ai_df,
                num_rows="dynamic",
                column_config={
                    "name": st.column_config.TextColumn("Entity Name", required=True),
                    "address": st.column_config.TextColumn("Address"),
                    "interest_type": st.column_config.SelectboxColumn(
                        "Interest Type",
                        options=INTEREST_TYPES
                    )
                },
                width='stretch',
                key=f"edt_ai_{fname}"
            )

    with tab_match:
        st.caption("Customer matching and related policies.")
        st.subheader("Customer")
        st.caption(
            "Customer matching uses the insured name, policy number, and drivers from Overview / Inventory."
        )
        confirm_key = f"confirm_customer_id_{fname}"
        owner_widget_key = f"commercial_owner_input_{fname}"
        owner_storage_key = f"commercial_owner_name_{fname}"
        if confirm_key not in st.session_state:
            st.session_state[confirm_key] = None
        if owner_storage_key not in st.session_state:
            st.session_state[owner_storage_key] = ""

        policy_type = (classification or {}).get("policy_type", "")
        data_for_resolve = copy.deepcopy(current_item["data"])
        rp = data_for_resolve.setdefault("policy", {})
        rp["insured_name"] = r_ins_name
        rp["policy_number"] = r_pol_num
        data_for_resolve["classification"] = dict(classification or {})
        if not edited_d.empty:
            data_for_resolve["drivers"] = _dataframe_to_record_list(edited_d)
        embedded_owner = CustomerResolver.extract_embedded_owner_name(r_ins_name)

        customer_session = get_session(st.session_state.db_engine)
        try:
            resolved = CustomerResolver(customer_session).resolve(data_for_resolve)
            conf = resolved.get("confidence")
            res_customer = resolved.get("customer")

            if conf == "confirmed" and res_customer is not None:
                customer = customer_session.query(Customer).get(res_customer.id)
                if customer:
                    st.success(f"✅ Matched to: **{customer.full_name}**")
                    other_pols = [
                        op
                        for op in (customer.policies or [])
                        if (op.policy_number or "") != (r_pol_num or "").strip()
                    ]
                    if other_pols:
                        st.caption("Their other policies with us:")
                        for op in other_pols[:5]:
                            icon = (
                                "✅"
                                if (op.policy_status or "").lower() == "active"
                                else "⏰"
                            )
                            st.markdown(
                                f"{icon} `{op.policy_number}` {op.policy_type} "
                                f"— {_carrier_display(op.carrier_name, getattr(op, 'underwriter_name', None))}"
                            )
            elif conf == "suggested" and res_customer is not None:
                customer = customer_session.query(Customer).get(res_customer.id)
                if customer:
                    st.warning(
                        f"⚠️ Possible match: **{customer.full_name}** — "
                        f"{resolved.get('match_reason', 'Needs review')}"
                    )
                    c1, c2 = st.columns(2)
                    if c1.button("✅ Yes, same customer", key=f"yes_customer_{fname}"):
                        st.session_state[confirm_key] = customer.id
                    if c2.button("❌ No, different person", key=f"no_customer_{fname}"):
                        st.session_state[confirm_key] = None
                    chosen = st.session_state.get(confirm_key)
                    if chosen == customer.id:
                        st.success("Will link to this customer on save.")
                    elif chosen is None:
                        st.caption("Will not auto-link this suggestion.")
            else:
                st.info("🆕 New customer will be created")
                if policy_type != "personal_auto":
                    business_name = (p.get("business_name") or "").strip()
                    org_insured = is_organization_name(r_ins_name) or is_organization_name(business_name)
                    if embedded_owner:
                        st.success(f"Owner detected from DBA: **{embedded_owner['owner_name']}**")
                        st.caption("The full insured/DBA name will be saved as a business entity.")
                        st.session_state[owner_storage_key] = ""
                    elif org_insured:
                        display_name = r_ins_name.strip() or business_name
                        st.success(f"Organization named insured: **{display_name}**")
                        st.caption(
                            "This commercial account will be saved under the organization name. "
                            "Owner / principal is optional."
                        )
                        owner_name = st.text_input(
                            "Owner / Principal Name (optional)",
                            placeholder="e.g. fleet contact or principal",
                            key=owner_widget_key,
                        )
                        if owner_name.strip():
                            st.session_state[owner_storage_key] = owner_name.strip()
                        else:
                            st.session_state[owner_storage_key] = ""
                    else:
                        st.markdown("**Commercial — who is the owner?**")
                        owner_name = st.text_input(
                            "Owner / Principal Name",
                            placeholder="e.g. Ayaz Demir",
                            key=owner_widget_key,
                        )
                        if owner_name.strip():
                            st.session_state[owner_storage_key] = owner_name.strip()
                        else:
                            st.session_state[owner_storage_key] = ""
        finally:
            customer_session.close()

        related = (current_item["data"].get("_related_policy_candidates") or [])[:3]
        if related:
            st.divider()
            st.subheader("Potential Related Policies")
            st.caption("Found existing policies that may be related to this one.")
            relationship_session = get_session(st.session_state.db_engine)
            relationship_review = app_runtime.policy_review(
                relationship_session,
                actor=current_audit_actor(st.session_state),
            )
            try:
                for match in related:
                    render_related_policy(match, current_item, relationship_review)
            finally:
                relationship_session.close()

    # Action footer: duplicate preview + save/discard (always visible below section tabs).
    with st.container(border=True):
        st.markdown("##### Save")

        original_extraction_result = copy.deepcopy(current_item["data"])
        review_extraction_result = copy.deepcopy(current_item["data"])
        pol_save = review_extraction_result.setdefault("policy", {})
        pol_save.update(
            {
                "carrier_name": r_carrier,
                "underwriter_name": r_underwriter,
                "naic_number": r_naic,
                "policy_number": r_pol_num,
                "effective_date": r_eff,
                "expiration_date": r_exp,
                "insured_name": r_ins_name,
                "insured_address": r_ins_addr,
                "insured_city": r_ins_city,
                "insured_state_code": r_ins_state,
                "insured_zip": r_ins_zip,
                "liability_limit": r_liab,
                "gl_occurrence_limit": r_gl_occurrence,
                "gl_general_aggregate": r_gl_aggregate,
                "gl_products_completed_operations_aggregate": r_gl_products,
                "cargo_limit": r_cargo,
                "cargo_deductible": r_cargo_ded,
                "reefer_limit": r_reefer,
                "reefer_deductible": r_reefer_ded,
                "um_uim_limit": r_um,
                "med_pay_limit": r_med,
                "pip_limit": r_pip,
                "comp_deductible": r_comp,
                "coll_deductible": r_coll,
                "account_type": p.get("account_type"),
                "document_type": document_type,
                "premium": r_premium,
                "business_name": p.get("business_name"),
                "financial_responsibility_name": p.get("financial_responsibility_name"),
                "status": r_status,
                "field_confidences": confidence_map,
            }
        )
        review_extraction_result["classification"] = dict(classification or {})
        saved_vehicles = _dataframe_to_record_list(edited_v)
        # Strip review-only deductible columns from vehicle rows before persistence.
        clean_vehicles = []
        for vehicle in saved_vehicles:
            row = dict(vehicle)
            row.pop("comp_deductible", None)
            row.pop("coll_deductible", None)
            clean_vehicles.append(row)
        review_extraction_result["vehicles"] = _normalized_collection_records("vehicles", clean_vehicles)
        review_extraction_result["drivers"] = _normalized_collection_records(
            "drivers", _dataframe_to_record_list(edited_d)
        )
        edited_covs = _coverages_from_editor_rows(c_data, edited_c)
        review_extraction_result["coverages"] = _merge_vehicle_deductible_edits(
            saved_vehicles,
            edited_covs,
        )
        review_extraction_result["additional_interests"] = _normalized_collection_records(
            "interests", _dataframe_to_record_list(edited_ai)
        )
        review_extraction_result["_review_confirm_customer_id"] = st.session_state.get(confirm_key)
        review_extraction_result["_review_commercial_owner_name"] = (
            (st.session_state.get(owner_storage_key) or "").strip()
        )

        if (
            review_extraction_result.get("policy_data_source") == "coi_summary"
            and (review_extraction_result.get("coi_summary") or {}).get("policies")
        ):
            review_extraction_result.pop("coi_summary", None)
            review_extraction_result["policy_data_source"] = (
                document_type or "certificate_of_insurance"
            )

        duplicate_info = {"status": "no_match"}
        diff_preview = None
        review_preview = PolicyReviewPreview(
            duplicate_info=duplicate_info,
            diff_preview=None,
            has_existing_policy=False,
            duplicate_action="create_new",
        )
        duplicate_session = get_session(st.session_state.db_engine)
        duplicate_service = app_runtime.policy_review(
            duplicate_session,
            actor=current_audit_actor(st.session_state),
        )
        preview_error: str | None = None
        try:
            review_preview = duplicate_service.preview(review_extraction_result)
            duplicate_info = review_preview.duplicate_info
            diff_preview = review_preview.diff_preview
        except Exception as exc:
            preview_error = str(exc)
        finally:
            duplicate_session.close()

        _render_duplicate_preview(
            duplicate_info,
            diff_preview,
            incoming_payload=review_extraction_result,
            current_payload=(diff_preview or {}).get("current_payload"),
        )

        if preview_error:
            st.error(f"Could not load duplicate preview: {preview_error}")
        else:
            is_exact_noop = bool(
                duplicate_info.get("status") == "exact_policy_match"
                and diff_preview is not None
                and not diff_preview.get("is_changed")
            )
            if is_exact_noop:
                noop_session = get_session(st.session_state.db_engine)
                noop_service = app_runtime.policy_review(
                    noop_session,
                    actor=current_audit_actor(st.session_state),
                )
                try:
                    noop_service.record_noop_match(
                        review_extraction_result,
                        int(duplicate_info["existing_policy_id"]),
                    )
                except Exception:
                    # A trace-link failure must not turn a truthful no-op into a policy update.
                    st.warning("The policy is unchanged, but its extraction trace could not be linked.")
                finally:
                    noop_session.close()

            b_col1, b_col2, b_col3 = st.columns([1, 1, 1])
            has_existing_policy = review_preview.has_existing_policy
            primary_label, next_label = _review_button_labels(has_existing_policy)
            saved = b_col1.button(
                primary_label,
                type="secondary",
                key=f"save_review_{fname}",
                disabled=is_exact_noop,
            )
            save_next = b_col2.button(
                next_label,
                type="primary",
                key=f"save_next_review_{fname}",
                disabled=is_exact_noop,
            )
            discarded = b_col3.button("🗑️ Discard", key=f"discard_review_{fname}")
            if has_existing_policy:
                if is_exact_noop:
                    st.caption("Update is disabled until a reviewer makes a real change.")
                else:
                    st.caption("To create a separate policy entry instead, edit the incoming policy number first.")

            if saved or save_next:
                session = get_session(st.session_state.db_engine)
                service = app_runtime.policy_review(
                    session,
                    actor=current_audit_actor(st.session_state),
                )
                try:
                    result = service.save(
                        ReviewSaveCommand(
                            idempotency_key=f"streamlit-{fname}",
                            extraction_result=review_extraction_result,
                            original_extraction_result=original_extraction_result,
                            has_existing_policy=has_existing_policy,
                            review_identity=ReviewIdentityDecision.from_payload(
                                review_extraction_result
                            ),
                        )
                    )

                    if result.success:
                        st.toast(f"✅ Saved {r_pol_num}!")
                        st.session_state.pop(confirm_key, None)
                        st.session_state.pop(owner_storage_key, None)
                        st.session_state["review_queue"].pop(0)
                        st.rerun()
                    else:
                        st.toast(f"⚠️ Could not save: {result.message}", icon="⚠️")

                except Exception as e:
                    st.toast(f"❌ Save failed: {e}", icon="❌")
                finally:
                    session.close()

            if discarded:
                st.session_state.pop(confirm_key, None)
                st.session_state.pop(owner_storage_key, None)
                st.session_state["review_queue"].pop(0)
                st.rerun()
