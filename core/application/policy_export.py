"""Build nested policy export payloads for Excel/CSV reports."""

from __future__ import annotations

from collections.abc import Sequence

from core.database import Policy
from core.application.policy_lifecycle import policy_status_display
from core.policy_limits import format_policy_limits, resolve_policy_limits


def _vehicle_types_summary(policy: Policy) -> str:
    v_types = [v.vehicle_type for v in policy.vehicles if v.vehicle_type]
    v_types_unique = sorted(set(v_types))
    return ", ".join(v_types_unique) if v_types_unique else "N/A"


def build_policy_export_entries(policies: Sequence[Policy]) -> list[dict]:
    """Return list of {policy, vehicles, coverages, drivers, additional_interests} dicts."""
    export_data: list[dict] = []

    for policy in policies:
        limit_view = resolve_policy_limits(policy)
        limit_display = format_policy_limits(limit_view)
        _, _, status_raw = policy_status_display(policy)
        v_types_str = _vehicle_types_summary(policy)

        entry = {
            "policy": {
                "carrier_name": policy.carrier_name,
                "underwriter_name": policy.underwriter_name,
                "naic_number": policy.naic_number,
                "policy_number": policy.policy_number,
                "effective_date": str(policy.effective_date),
                "expiration_date": str(policy.expiration_date),
                "account_type": policy.account_type,
                "policy_type": policy.policy_type,
                "status": status_raw,
                "classification_confidence": policy.classification_confidence,
                "classification_signals": policy.classification_signals,
                "insured_name": policy.insured_name,
                "business_name": policy.business_name,
                "insured_address": policy.insured_address,
                "insured_city": policy.insured_city,
                "insured_state_code": policy.insured_state_code,
                "insured_zip": policy.insured_zip,
                "premium": policy.premium,
                "state": policy.state,
                "financial_responsibility_name": policy.financial_responsibility_name,
                "liability_limit": limit_display["liability_limit"],
                "general_liability_limit": limit_display["general_liability_limit"],
                "vehicle_types_summary": v_types_str,
                "cargo_limit": limit_display["cargo_limit"],
                "cargo_deductible": limit_display["cargo_deductible"],
                "has_full_collision": policy.has_full_collision,
                "has_general_liability": policy.has_general_liability,
                "has_auto_liability": policy.has_auto_liability,
            },
            "vehicles": [
                {
                    "year": v.year,
                    "make": v.make,
                    "model": v.model,
                    "vin": v.vin,
                    "gvw": v.gvw,
                    "type": v.vehicle_type,
                    "chassis": v.chassis,
                    "body": v.body,
                }
                for v in policy.vehicles
            ],
            "coverages": [
                {
                    "type": c.type,
                    "coverage_code": c.coverage_code,
                    "family": c.family,
                    "per_person": c.per_person,
                    "per_accident": c.per_accident,
                    "per_occurrence": c.per_occurrence,
                    "combined_single_limit": c.combined_single_limit,
                    "aggregate": c.aggregate,
                    "deductible": c.deductible,
                }
                for c in policy.coverages
            ],
            "drivers": [
                {"full_name": d.full_name, "license_number": d.license_number}
                for d in policy.drivers
            ],
            "additional_interests": [
                {"name": a.name, "address": a.address}
                for a in policy.additional_interests
            ],
        }
        export_data.append(entry)

    return export_data
