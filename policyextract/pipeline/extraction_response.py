"""Parse and normalize Gemini JSON extraction payloads."""

import json
import re
from typing import Any

from policyextract._logging import logger
from policyextract._util.vehicle import vin_for_storage
from policyextract.registry.capabilities import (
    COI_AUTO_LINE,
    COI_GENERAL_LIABILITY_LINE,
    has_capability,
)

from .extraction_types import ExtractionContext

_STREET_SUFFIXES = (
    "AVE|AVENUE|BLVD|BOULEVARD|CIR|CIRCLE|CT|COURT|DR|DRIVE|HWY|HIGHWAY|"
    "LN|LANE|PKWY|PARKWAY|PL|PLACE|RD|ROAD|ST|STREET|TER|TERRACE|TRL|TRAIL|WAY"
)
_US_ADDRESS_RE = re.compile(
    rf"^(?P<street>.+?\b(?:{_STREET_SUFFIXES})\.?"
    rf"(?:\s+(?:APT|UNIT|STE|SUITE|#)\s*\w+)?)\s+"
    rf"(?P<city>[A-Za-z][A-Za-z .'-]+),\s*(?P<state>[A-Z]{{2}})\s+"
    rf"(?P<zip>\d{{5}}(?:-\d{{4}})?)$",
    flags=re.IGNORECASE,
)


def parse_json_response(text: str, ctx: ExtractionContext | None = None) -> dict:
    """Centralized result parser to handle Gemini's list/dict inconsistency recursively."""
    try:
        data = json.loads(text)
        while isinstance(data, list):
            if ctx:
                ctx.usage_metadata["json_unwraps"] = ctx.usage_metadata.get("json_unwraps", 0) + 1

            if not data:
                return {}
            data = data[0]

        if isinstance(data, dict):
            return data
        return {}
    except Exception as e:
        logger.error(f"JSON Parse Error: {e}")
        if ctx:
            ctx.errors.append(f"parse_error:{e}")
            ctx.usage_metadata["parse_error"] = str(e)
        return {}


def _clean_text(value: Any) -> Any:
    if value is None:
        return None
    if not isinstance(value, str):
        return value
    compact = " ".join(value.replace("\u200b", "").split()).strip()
    if not compact:
        return None
    if compact.lower() in {"null", "none", "n/a", "-"}:
        return None
    return compact


def _object_section(raw_data: dict, key: str) -> dict:
    section = raw_data.get(key)
    return section if isinstance(section, dict) else {}


def _pick_first_nonempty(policy_rows: list[dict], key: str):
    for row in policy_rows:
        raw = row.get(key)
        if isinstance(raw, (dict, list)):
            continue
        val = _clean_text(raw)
        if val is not None:
            return val
    return None


def _parse_us_address(address: str | None) -> dict:
    clean = _clean_text(address)
    if not isinstance(clean, str):
        return {"address": clean, "city": None, "state_code": None, "zip": None}
    match = _US_ADDRESS_RE.match(clean)
    if not match:
        return {"address": clean, "city": None, "state_code": None, "zip": None}
    return {
        "address": match.group("street").strip(),
        "city": match.group("city").strip(),
        "state_code": match.group("state").strip(),
        "zip": match.group("zip").strip(),
    }


def _aggregate_coi_limits(policy_rows: list[dict]) -> dict[str, Any]:
    aggregated_limits: dict[str, Any] = {}
    for row in policy_rows:
        limits = row.get("limits") if isinstance(row.get("limits"), dict) else {}
        for limit_key, limit_val in limits.items():
            clean_limit = _clean_text(limit_val)
            if clean_limit is not None and aggregated_limits.get(limit_key) in (
                None,
                "",
            ):
                aggregated_limits[limit_key] = clean_limit
        row_text = " ".join(str(v) for v in row.values() if not isinstance(v, (dict, list)) and v)
        limit_text = " ".join(str(v) for v in limits.values() if v)
        medpay_evidence = f"{row_text} {limit_text}".lower()
        if (
            aggregated_limits.get("med_pay_limit") in (None, "")
            and ("medical payments" in medpay_evidence or "med pay" in medpay_evidence)
            and ("incl" in medpay_evidence or "included" in medpay_evidence)
        ):
            aggregated_limits["med_pay_limit"] = "Included"
    return aggregated_limits


def normalize_coi_result(raw_data: dict, fallback_classification: dict) -> dict:
    raw_policies = raw_data.get("policies")
    policies = raw_policies if isinstance(raw_policies, list) else []
    policy_rows = [p for p in policies if isinstance(p, dict)]
    # Isolate the flattened policy summary to the primary (first) policy row so
    # fields and limits from sibling policies in a multi-policy COI are never
    # scrambled together. All policy rows remain intact under coi_summary.policies.
    primary_rows = policy_rows[:1]
    aggregated_limits = _aggregate_coi_limits(primary_rows)
    # Empty ACORD section headings are not selected benefits. Keep malformed
    # rows with an amount, descriptor, or invalid limits container so validation
    # can explain the problem.
    raw_coverages = raw_data.get("coverages")
    coverages = (
        [
            row
            for row in raw_coverages
            if not (
                isinstance(row, dict)
                and not row.get("coverage_code")
                and row.get("deductible") is None
                and not row.get("limit_descriptor")
                and isinstance(row.get("limits"), (dict, type(None)))
                and not any(value is not None for value in (row.get("limits") or {}).values())
            )
        ]
        if isinstance(raw_coverages, list)
        else []
    )

    classification = raw_data.get("classification") or fallback_classification or {}
    if "document_type" not in classification:
        classification["document_type"] = "certificate_of_insurance"

    insured_section = _object_section(raw_data, "insured")
    parsed_insured_address = _parse_us_address(insured_section.get("address"))
    insured_city = _clean_text(insured_section.get("city")) or parsed_insured_address["city"]
    insured_state_code = (
        _clean_text(insured_section.get("state_code"))
        or _clean_text(insured_section.get("state"))
        or parsed_insured_address["state_code"]
    )
    insured_zip = _clean_text(insured_section.get("zip")) or parsed_insured_address["zip"]
    classified_policy_type = (classification.get("policy_type") or "").lower()
    has_gl = bool(
        aggregated_limits.get("general_liability_limit")
        or has_capability(classified_policy_type, COI_GENERAL_LIABILITY_LINE)
        or any(
            isinstance(row.get("policy_type"), str) and "general" in row["policy_type"].lower()
            for row in primary_rows
        )
    )
    has_auto = bool(
        aggregated_limits.get("liability_limit")
        or has_capability(classified_policy_type, COI_AUTO_LINE)
        or any(
            isinstance(row.get("policy_type"), str) and "auto" in row["policy_type"].lower()
            for row in primary_rows
        )
    )

    normalized_policy = {
        "carrier_name": _pick_first_nonempty(primary_rows, "carrier_name"),
        "underwriter_name": _pick_first_nonempty(primary_rows, "underwriter_name"),
        "naic_number": _pick_first_nonempty(primary_rows, "naic_number"),
        "policy_number": _pick_first_nonempty(primary_rows, "policy_number"),
        "effective_date": _pick_first_nonempty(primary_rows, "effective_date"),
        "expiration_date": _pick_first_nonempty(primary_rows, "expiration_date"),
        "insured_name": _clean_text(insured_section.get("name")),
        "insured_address": parsed_insured_address["address"],
        "insured_city": insured_city,
        "insured_state_code": insured_state_code,
        "insured_zip": insured_zip,
        "financial_responsibility_name": _clean_text(
            _object_section(raw_data, "producer").get("name")
        ),
        "liability_limit": aggregated_limits.get("liability_limit"),
        "general_liability_limit": aggregated_limits.get("general_liability_limit"),
        "cargo_limit": aggregated_limits.get("cargo_limit"),
        "cargo_deductible": aggregated_limits.get("cargo_deductible"),
        "um_uim_limit": aggregated_limits.get("um_uim_limit"),
        "med_pay_limit": aggregated_limits.get("med_pay_limit"),
        "pip_limit": aggregated_limits.get("pip_limit"),
        "comp_deductible": aggregated_limits.get("comp_deductible"),
        "coll_deductible": aggregated_limits.get("coll_deductible"),
        "has_general_liability": has_gl,
        "has_auto_liability": has_auto,
    }

    raw_vehicles = raw_data.get("vehicles")
    raw_drivers = raw_data.get("drivers")
    return {
        "classification": classification,
        "policy": normalized_policy,
        "compliance": {},
        "coverages": coverages,
        "vehicles": raw_vehicles if raw_vehicles is not None else [],
        "drivers": raw_drivers if raw_drivers is not None else [],
        "coi_summary": {
            "certificate_holder": _object_section(raw_data, "certificate_holder"),
            "insured": {
                **insured_section,
                "address": parsed_insured_address["address"],
                "city": insured_city,
                "state_code": insured_state_code,
                "zip": insured_zip,
            },
            "producer": _object_section(raw_data, "producer"),
            "policies": raw_policies if raw_policies is not None else [],
            "additional_insured_text": raw_data.get("additional_insured_text"),
            "cancellation_notice_days": raw_data.get("cancellation_notice_days"),
            "description_of_operations": raw_data.get("description_of_operations"),
        },
    }


def normalize_endorsement_result(
    raw_data: dict, fallback_classification: dict, file_hash: str
) -> dict:
    classification = raw_data.get("classification") or fallback_classification or {}
    if "document_type" not in classification:
        classification["document_type"] = "endorsement"
    endorsement = {
        "parent_policy_number": raw_data.get("parent_policy_number"),
        "endorsement_type": raw_data.get("endorsement_type"),
        "endorsement_form_number": raw_data.get("endorsement_form_number"),
        "effective_date": raw_data.get("effective_date"),
        "changes_summary": raw_data.get("changes_summary"),
        "file_hash": file_hash,
    }
    return {
        "classification": classification,
        "endorsement": endorsement,
    }


def clean_coverage_zeros(coverages: list) -> list:
    """
    Gemini's structured output fills missing INTEGER fields with 0 instead of null.
    Preserve explicit zero deductibles; they are different from missing values.
    """
    limit_keys = {
        "per_person",
        "per_accident",
        "per_occurrence",
        "combined_single_limit",
        "aggregate",
    }
    for c in coverages:
        if isinstance(c.get("limits"), dict):
            for k in limit_keys:
                if c["limits"].get(k) == 0:
                    c["limits"][k] = None
        if "vehicle_vin" in c:
            # Store it the way vehicles[].vin is stored, so the row still names its
            # vehicle; an invalid VIN stays visible for validation to flag.
            c["vehicle_vin"] = vin_for_storage(c["vehicle_vin"])
    return coverages
