"""Build canonical COI generation payloads from ORM policies."""

from __future__ import annotations

import json
import re

from core.database import Policy
from policyextract._util.naic import normalize_naic
from policyextract.ontology.limits import format_policy_limits, resolve_policy_limits
from utils.vehicle_utils import get_vehicle_model_for_display


def format_coi_vehicle_label(vehicle) -> str:
    """Render vehicle for COI descriptions: 'Year Make Model VIN'."""
    year = str(getattr(vehicle, "year", "") or "").strip()
    make = str(getattr(vehicle, "make", "") or "").strip()
    model = get_vehicle_model_for_display(vehicle)
    vin = str(getattr(vehicle, "vin", "") or "").strip()
    parts = [p for p in (year, make, model, vin) if p]
    return " ".join(parts) if parts else "Vehicle"


class COIService:
    @classmethod
    def build_generation_payload(cls, p: Policy, overrides: dict | None = None) -> dict:
        """Build the canonical payload consumed by COIGenerator."""
        overrides = overrides or {}

        def attr(name: str):
            return getattr(p, name, None)

        def clean_text(value):
            if value is None:
                return None
            if not isinstance(value, str):
                return value
            compact = " ".join(value.replace("\u200b", "").split()).strip()
            if not compact:
                return None
            if compact.lower() in {"null", "none", "n/a", "nan", "-"}:
                return None
            return compact

        insurer_name = (
            clean_text(attr("underwriter_name")) or clean_text(attr("carrier_name")) or ""
        )
        naic_number = normalize_naic(attr("naic_number")) or ""
        limit_view = resolve_policy_limits(p)
        limit_fields = format_policy_limits(limit_view)

        try:
            extras = json.loads(attr("extraction_extras") or "{}")
        except (ValueError, TypeError):
            extras = {}
        extensions = attr("product_extensions") or (
            extras.get("product_extensions") if isinstance(extras, dict) else None
        )
        if not isinstance(extensions, dict):
            extensions = {}
        endorsements = extensions.get("general_liability.endorsements")
        auto = limit_view.auto_liability.structured or {}
        symbols = set()
        if limit_fields["has_auto_liability"] and isinstance(extras, dict):
            vins = {
                str(v.vin).strip().upper()
                for v in (attr("vehicles") or ())
                if getattr(v, "vin", None)
            }
            for row in extras.get("vehicles_ontology") or ():
                if isinstance(row, dict) and str(row.get("vin") or "").strip().upper() in vins:
                    symbols.update(re.split(r"[, /]+", str(row.get("covered_auto_symbols") or "")))
        payload = {
            "auto_symbols": sorted(symbols - {""}),
            "carrier_name": insurer_name,
            "display_carrier_name": attr("carrier_name"),
            "underwriter_name": attr("underwriter_name"),
            "naic_number": naic_number,
            "policy_number": attr("policy_number"),
            "effective_date": attr("effective_date"),
            "expiration_date": attr("expiration_date"),
            "liability_limit": limit_fields["liability_limit"],
            "non_trucking_liability_limit": limit_fields["non_trucking_liability_limit"],
            "non_trucking_liability_label": limit_fields["non_trucking_liability_label"],
            "general_liability_limit": limit_fields["general_liability_limit"],
            "auto_split": auto if auto.get("type") == "split" else {},
            "gl_policy_backed": limit_fields["has_general_liability"],
            "gl_fire_damage_limit": limit_fields["gl_fire_damage_limit"],
            "gl_med_exp_limit": limit_fields["gl_med_exp_limit"],
            "gl_personal_adv_limit": limit_fields["gl_personal_adv_limit"],
            "gl_trigger": extensions.get("general_liability.coverage_trigger", "occurrence"),
            "gl_aggregate_per": extensions.get("general_liability.aggregate_applies_per", "policy"),
            "gl_aggregate_other": extensions.get("general_liability.aggregate_applies_other_text")
            or "",
            "gl_waiver": isinstance(endorsements, dict)
            and endorsements.get("waiver_of_subrogation") is True,
            "gl_occurrence_limit": limit_fields["gl_occurrence_limit"],
            "gl_general_aggregate": limit_fields["gl_general_aggregate"],
            "gl_products_aggregate": limit_fields["gl_products_completed_operations_aggregate"],
            "cargo_limit": limit_fields["cargo_limit"],
            "cargo_deductible": limit_fields["cargo_deductible"],
            "reefer_limit": limit_fields["reefer_limit"],
            "reefer_deductible": limit_fields["reefer_deductible"],
            "comp_deductible": limit_fields["comp_deductible"],
            "coll_deductible": limit_fields["coll_deductible"],
            "has_general_liability": limit_fields["has_general_liability"],
            "has_auto_liability": limit_fields["has_auto_liability"],
            "has_non_trucking_liability": limit_fields["has_non_trucking_liability"],
            "has_cargo": limit_fields["has_cargo"],
            "has_reefer": limit_fields["has_reefer"],
            "insured_name": attr("insured_name"),
            "insured_address": attr("insured_address"),
            "insured_city": attr("insured_city"),
            "insured_state_code": attr("insured_state_code"),
            "insured_zip": attr("insured_zip"),
            "vehicle_list_str": "",
            "driver_list_str": "",
        }
        payload.update({k: v for k, v in overrides.items() if v is not None})
        return payload

    @staticmethod
    def prepare_coi_data(p: Policy, vehicles=None):
        """Payload and standard description lines.

        ``vehicles`` limits the vehicle-specific lines (Vehicle List, BAP
        symbols) to a selection; None or empty lists every vehicle on the policy.
        """
        from reporting.acord_view import build_acord_view_from_orm_policy

        p_data = COIService.build_generation_payload(p)
        listed = list(vehicles) if vehicles else list(p.vehicles or [])
        selected_vins = (
            {str(v.vin).strip() for v in listed if getattr(v, "vin", None)} if vehicles else None
        )

        desc_lines = []
        if listed:
            v_str = ", ".join([format_coi_vehicle_label(v) for v in listed])
            desc_lines.append(f"Vehicle List: {v_str}")
            p_data["vehicle_list_str"] = v_str
        if p.drivers:
            d_str = ", ".join([d.full_name for d in p.drivers])
            desc_lines.append(f"Driver List: {d_str}")
            p_data["driver_list_str"] = d_str

        av = build_acord_view_from_orm_policy(p)
        comp = av.get("compliance") or {}
        if comp.get("mcs90"):
            desc_lines.append(f"MCS-90: {comp.get('mcs90')}")
        if comp.get("motor_carrier_id"):
            desc_lines.append(f"MC # / motor carrier: {comp.get('motor_carrier_id')}")
        if comp.get("dot"):
            desc_lines.append(f"USDOT: {comp.get('dot')}")
        for de in comp.get("doc_endorsements") or []:
            if not isinstance(de, dict):
                continue
            fid = (de.get("form_id") or "").strip()
            nms = de.get("named_individuals") or []
            nms_s = ", ".join(str(x) for x in nms) if nms else ""
            if fid or nms_s:
                desc_lines.append(
                    f"Drive Other Car / DOC: {fid or '—'}" + (f" — named: {nms_s}" if nms_s else "")
                )
        for vrow in av.get("acord_127_vehicles") or []:
            if (
                selected_vins is not None
                and str(vrow.get("vin") or "").strip() not in selected_vins
            ):
                continue
            sym = vrow.get("covered_auto_symbols")
            if sym and str(sym).strip().lower() not in ("null", "none", ""):
                vlabel = vrow.get("vin") or "vehicle"
                desc_lines.append(f"BAP symbols ({vlabel}): {sym}")
        auto25 = av.get("acord_25_automobile_liability") or {}
        if auto25.get("um_stacked_effective"):
            desc_lines.append(f"UM stacked (effective): {auto25.get('um_stacked_effective')}")
        cbf = av.get("coverages_by_family") or {}
        hnoa_seen: set[str] = set()
        for rows in cbf.values():
            for r in rows or []:
                hb = r.get("hnoa_basis")
                ha = r.get("hnoa_attached_to")
                if not (hb or ha):
                    continue
                cc = r.get("coverage_code") or "coverage"
                sig = f"{cc}|{hb}|{ha}"
                if sig in hnoa_seen:
                    continue
                hnoa_seen.add(sig)
                msg = f"Hired/Non-Owned ({cc}): {hb or '—'}"
                if ha:
                    msg += f" (attached: {ha})"
                desc_lines.append(msg)

        return p_data, desc_lines
