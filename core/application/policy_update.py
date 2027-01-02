"""Resolve document authority and omissions before constructing a full canonical draft."""

from __future__ import annotations

from typing import Literal

from core.application.errors import ApplicationValidationError
from core.collection_compare import (
    additional_interest_compare_sig,
    collection_signatures,
    match_signatures,
    policy_collection_payload,
    stored_product_extensions,
)
from core.coverage_persistence import norm_vin
from core.database import Policy, Vehicle
from utils.text_utils import normalize_string

UpdateMode = Literal["merge", "replace_schedules"]
AUTHORITATIVE = {"declarations_page", "renewal_declarations", "application"}
CLASSIFICATIONS = "general_liability.classifications"
ADDRESS = ("insured_address", "insured_city", "insured_state_code", "insured_zip")


def checked_update_mode(value) -> UpdateMode | None:
    if value not in (None, "merge", "replace_schedules"):
        raise ApplicationValidationError("Choose a valid policy update mode.")
    return value


def _same_term(policy, existing):
    return all(
        policy.get(key) and policy[key] == str(getattr(existing, key))
        for key in ("effective_date", "expiration_date")
    )


def _authority(source, existing):
    classification = source.get("classification") or {}
    doc = classification.get("document_type") or source.get("document_type")
    validation = source.get("validation")
    findings = validation.get("findings") if isinstance(validation, dict) else ()
    codes = {
        item.get("code")
        for item in (findings if isinstance(findings, (list, tuple)) else ())
        if isinstance(item, dict) and isinstance(item.get("code"), str)
    }
    codes.update(source.get("_source_reason_codes") or ())
    requested = checked_update_mode(source.get("update_mode"))
    if (
        doc in {"certificate_of_insurance", "memorandum"}
        or source.get("policy_data_source") == "coi_summary"
        or source.get("coi_summary")
        or source.get("_from_coi_summary")
    ):
        reason = "Certificates and memoranda are summaries. Full sync is unavailable."
        if existing.document_type in AUTHORITATIVE:
            reason += " This policy has declarations or an application. Check any changes against that document."
        return "merge", reason
    if codes & {"TRUNCATED_PACKET_REVIEW", "OUTPUT_TRUNCATED"}:
        return (
            "merge",
            "The extraction is incomplete. Full sync is unavailable for truncated documents.",
        )
    partial = False
    vehicles = source.get("vehicles")
    if (
        vehicles
        and len(existing.vehicles) >= 2
        and (
            existing.policy_type in {"commercial_auto", "personal_auto"}
            or classification.get("policy_type") in {"commercial_auto", "personal_auto"}
        )
        and _same_term(source["policy"], existing)
    ):
        known = {norm_vin(v.vin) for v in existing.vehicles} - {None}
        partial = not any(
            norm_vin(v.vin if isinstance(v, Vehicle) else v.get("vin")) in known
            for v in vehicles
            if isinstance(v, (dict, Vehicle))
        )
    if requested:
        return requested, ""
    if (
        doc not in AUTHORITATIVE
        or partial
        or codes & {"COVERAGE_SIGNAL_OMISSION", "VERIFICATION_INCOMPLETE"}
    ):
        return "merge", ""
    return "replace_schedules", ""


def hydrate_scalars(source: dict, existing: Policy) -> None:
    """An explicit empty review value is a clear, never a missing PDF fact."""
    policy = source["policy"]
    keys = ["financial_responsibility_name", "state", "business_name"]
    if not normalize_string(policy.get("insured_address")):
        # A partial location cannot replace part of a street-backed address.
        # Without a street on either side, each locality field stands on its own.
        has_street = bool(normalize_string(existing.insured_address))
        edited = source.get("_review_policy_fields", ())
        for key in ADDRESS:
            if key not in edited and (has_street or not normalize_string(policy.get(key))):
                policy[key] = getattr(existing, key)
    if (
        policy.get("premium") is None
        and not policy.get("premium_amount")
        and _same_term(policy, existing)
    ):
        keys.extend(("premium", "premium_amount", "premium_currency", "premium_source"))
    if policy.get("premium") == "":
        policy.update(premium_amount=None, premium_currency=None, premium_source=None)
    carrier = normalize_string(policy.get("carrier_name"))
    if carrier and carrier == normalize_string(existing.carrier_name):
        keys.append("underwriter_name")
        if existing.naic_number and (
            source.get("_review_omitted_naic")
            or (policy.get("naic_number") is None and not policy.get("naic"))
        ):
            policy["naic_number"] = existing.naic_number
    for key in keys:
        if policy.get(key) is None:
            policy[key] = getattr(existing, key)


def _matches(kind, prior, incoming):
    return match_signatures(
        kind, collection_signatures(kind, prior), collection_signatures(kind, incoming)
    )


def _interests(prior, incoming):
    """Union without weakening a role or coalescing different known addresses."""
    result = list(prior)
    for row in incoming:
        name, address, role = additional_interest_compare_sig(row)
        if not name:
            continue
        compatible = []
        for index, old in enumerate(result):
            old_name, old_address, old_role = additional_interest_compare_sig(old)
            if name != old_name or (address and old_address and address != old_address):
                continue
            if role == old_role or (
                role in {"", "certificate holder"}
                and old_role in {"additional insured", "loss payee", "lienholder"}
            ):
                compatible.append((role != old_role, old_address != address, index))
        if not compatible:
            result.append(row)
            continue
        _, _, index = min(compatible)
        if address and not additional_interest_compare_sig(result[index])[1]:
            result[index]["address"] = row["address"]
    return result


def _merge_extensions(source, existing, target):
    extensions = stored_product_extensions(existing.extraction_extras)
    edited = source.get("_review_extension_overrides", {})
    for key, value in edited.items():
        # A blank control may clear a preserved GL fact absent from the PDF.
        if key in extensions and value is None:
            extensions[key] = None
        if key == "general_liability.endorsements" and isinstance(value, dict):
            prior = extensions.get(key) or {}
            incoming = target["product_extensions"].get(key) or {}
            target["product_extensions"][key] = {
                **prior,
                **incoming,
                **{
                    flag: flag_value
                    for flag, flag_value in value.items()
                    if flag in prior or flag_value
                },
            }
    for key, value in target["product_extensions"].items():
        if key not in edited:
            if value is None or value == "" or value == [] or value == {}:
                continue
            if (
                key.startswith("general_liability.")
                and target["policy"]["policy_type"] != "general_liability"
            ):
                continue
            if key == CLASSIFICATIONS and target["update_mode"] == "merge":
                prior = extensions.get(key) or []
                matched = set(_matches(key, prior, value).values())
                value = value + [row for index, row in enumerate(prior) if index not in matched]
        extensions[key] = value
    target["product_extensions"] = extensions


def hydrate_update(source: dict, existing: Policy, target: dict) -> None:
    """Turn a partial extraction plus explicit editor replacements into a full target."""
    mode, reason = _authority(source, existing)
    notices = []
    target.update(update_mode=mode, update_lock_reason=reason, update_notices=notices)
    current = policy_collection_payload(existing)
    edited = source.get("_review_collections", ())
    omitted_coverages = source.get("_coverage_schedule_omitted") and "coverages" not in edited
    for kind in ("vehicles", "drivers", "coverages"):
        if kind in edited:
            continue
        prior, incoming = current[kind], target[kind]
        if not prior:
            continue
        omitted = not incoming or (kind == "coverages" and omitted_coverages)
        if omitted:
            notices.append(
                f"No {kind} schedule was extracted. Kept the existing schedule ({len(prior)}). "
                "Remove rows in Review to clear it."
            )
        if not incoming:
            target[kind] = prior
            continue
        matches = _matches(kind, prior, incoming)
        if kind == "drivers":
            raw = [row for row in source[kind] if isinstance(row, dict) and row.get("full_name")]
            for new, old in matches.items():
                for key in ("license_number", "is_excluded"):
                    if raw[new].get(key) is None:
                        incoming[new][key] = prior[old][key]
        elif kind == "vehicles":
            raw = [
                row if isinstance(row, dict) else vars(row)
                for row in source[kind]
                if isinstance(row, Vehicle)
                or (isinstance(row, dict) and (row.get("vin") or row.get("make")))
            ]
            for new, old in matches.items():
                for key in ("gvw", "type", "chassis", "body"):
                    if key == "type" and raw[new].get("vehicle_type") is not None:
                        continue
                    if raw[new].get(key) is None and prior[old].get(key) is not None:
                        incoming[new][key] = prior[old][key]
                        if key == "type":
                            incoming[new]["vehicle_type"] = prior[old][key]
        if mode == "merge" or omitted:
            matched = set(matches.values())
            target[kind] = incoming + [row for i, row in enumerate(prior) if i not in matched]

    # An omitted coverage schedule may reference a vehicle omitted from a
    # nonempty declarations schedule. Preserve the FK along with the coverage.
    if "vehicles" not in edited and omitted_coverages:
        required = {norm_vin(c.get("vehicle_vin")) for c in current["coverages"]} - {None}
        missing = required - {norm_vin(v.get("vin")) for v in target["vehicles"]}
        if missing:
            target["vehicles"].extend(
                v for v in current["vehicles"] if norm_vin(v["vin"]) in missing
            )
            notices.append("Kept vehicles referenced by the preserved coverage schedule.")
    if "additional_interests" not in edited:
        target["additional_interests"] = _interests(
            current["additional_interests"], target["additional_interests"]
        )
    _merge_extensions(source, existing, target)
