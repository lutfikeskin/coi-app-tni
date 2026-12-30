"""ACORD 25 row eligibility, source identity and fixed insurer ordering."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from core.application.errors import ApplicationValidationError
from policyextract.ontology.display import format_limit_for_pdf

SLOT_LABELS = {
    "gl": "General Liability",
    "auto": "Automobile Liability",
    "umbrella": "Umbrella / Excess",
    "wc": "Workers Compensation",
    "cargo": "Motor Truck Cargo",
    "physical_damage": "Physical Damage",
    "ntl": "Non-Trucking Liability",
}
SLOT_ORDER = tuple(SLOT_LABELS)


def normalized(value):
    return " ".join((value or "").casefold().split())


def insured_key(value):
    return "".join(c for c in normalized(value) if c.isalnum())


@dataclass(frozen=True)
class CoiEligibility:
    reason: str = ""
    warning: str = ""
    future: bool = False

    @property
    def active(self):
        return not self.reason and not self.future


def evaluate_policy_coi_eligibility(policy, today: date) -> CoiEligibility:
    """Use inclusive expiration dates and check both legacy and canonical status."""
    term = getattr(policy, "policy_term", None)
    master = getattr(policy, "policy_master", None)
    states = {
        normalized(getattr(policy, "status", None)),
        normalized(getattr(policy, "policy_status", None)),
        normalized(getattr(term, "term_status", None)),
        normalized(getattr(master, "status", None)),
    } - {""}
    if getattr(policy, "replaced_by_policy_id", None):
        states.add("replaced")
    for blocked in ("canceled", "cancelled", "rescinded", "replaced"):
        if blocked in states:
            return CoiEligibility(f"This policy is {blocked} and cannot be used for a COI.")
    start, end = policy.effective_date, policy.expiration_date
    if isinstance(start, datetime):
        start = start.date()
    if isinstance(end, datetime):
        end = end.date()
    if end and end < today:
        return CoiEligibility(f"Policy expired on {end} — upload a renewal policy to issue a COI.")
    if "expired" in states:
        return CoiEligibility("Policy expired — upload a renewal policy to issue a COI.")
    if states - {"active", "future"}:
        return CoiEligibility("This policy is inactive and cannot be used for a COI.")
    if not normalized(policy.insured_name) or not normalized(policy.policy_number):
        return CoiEligibility("Insured name and policy number are required before composing a COI.")
    if (term or master) and not (
        term
        and master
        and term.policy_master_id == master.id
        and term.tenant_id == master.tenant_id
        and term.effective_date == start
        and term.expiration_date == end
    ):
        return CoiEligibility("Check the policy term before issuing a COI.")
    if (start and start > today) or "future" in states:
        return CoiEligibility(warning="Policy term has not started yet.", future=True)
    if end and (end - today).days <= 14:
        return CoiEligibility(warning=f"Policy expires soon on {end}.")
    return CoiEligibility()


def allocate_insurer_letters(lines: dict[str, dict]) -> dict[str, str]:
    """Return one stable letter per selected slot, independent of the entry point."""
    identities = {}
    letters = {}
    for slot in SLOT_ORDER:
        if slot not in lines:
            continue
        line = lines[slot]
        identity = (normalized(line.get("carrier_name")), normalized(line.get("naic_number")))
        if identity not in identities:
            if len(identities) >= 6:
                raise ApplicationValidationError(
                    "ACORD 25 supports at most 6 insurers per certificate."
                )
            identities[identity] = "ABCDEF"[len(identities)]
        letters[slot] = identities[identity]
    return letters


def line_codes(slot, data, coi_type, overrides):
    addl = "N" if coi_type == "Certificate Holder" else "Y"
    waiver = "Y" if slot == "gl" and data.get("gl_waiver") is True else "N"
    return (overrides.get(f"{slot}_addl_insd", addl), overrides.get(f"{slot}_subr_wvd", waiver))


def format_ntl_limit(raw_limit, *, remarks):
    """Keep the limit basis in Remarks. The Auto CSL box already names its basis."""
    cleaned = format_limit_for_pdf(raw_limit)
    if not cleaned:
        return ""
    basis = str(raw_limit).lower()
    for suffix in ("CSL", "Occ", "Agg"):
        if suffix.lower() in basis:
            if suffix == "CSL" and not remarks:
                return cleaned
            return f"{cleaned} {suffix}"
    return cleaned
