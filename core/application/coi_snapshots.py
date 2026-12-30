"""Freeze the resolved ACORD rows before delivery can advance a policy revision."""

from __future__ import annotations

from dataclasses import dataclass, fields
from datetime import date

from sqlalchemy import select

from core.application.coi_slots import SLOT_LABELS, allocate_insurer_letters, format_ntl_limit
from core.application.coi_sources import preparation_changed
from core.database import Policy, PolicyRevision
from policyextract._util.policy_number import normalize_policy_number_for_matching
from policyextract.ontology.display import format_limit_for_pdf


@dataclass(frozen=True)
class PrintedPolicy:
    slot: str
    policy_id: int | None
    policy_version: int
    policy_revision_id: int | None
    insurer_letter: str
    carrier_name: str
    naic_number: str
    policy_number: str
    policy_number_key: str | None
    effective_date: date | None
    expiration_date: date | None
    limits_json: dict[str, str]
    addl_insd: str
    subr_wvd: str

    @classmethod
    def from_record(cls, row):
        return cls(**{field.name: getattr(row, field.name) for field in fields(cls)})

    @property
    def label(self):
        return SLOT_LABELS[self.slot]


_LIMITS = {
    "gl": (
        "gl_occurrence_limit",
        "gl_fire_damage_limit",
        "gl_med_exp_limit",
        "gl_personal_adv_limit",
        "gl_general_aggregate",
        "gl_products_aggregate",
    ),
    "auto": ("liability_limit",),
    "cargo": ("cargo_limit", "cargo_deductible"),
    "physical_damage": ("comp_deductible", "coll_deductible"),
    "umbrella": ("umbrella_occurrence", "umbrella_aggregate"),
    "wc": ("wc_accident", "wc_employee", "wc_policy"),
    "ntl": ("non_trucking_liability_limit",),
}


def printed_limits(slot, line, *, remarks):
    keys = _LIMITS[slot]
    if slot == "auto" and line["auto_split"]:
        return {
            k: format_limit_for_pdf(line["auto_split"].get(k))
            for k in ("bi_person", "bi_accident", "pd_accident")
        }
    if slot == "cargo" and line["has_reefer"]:
        keys += ("reefer_limit", "reefer_deductible")
    if slot == "ntl":
        return {keys[0]: format_ntl_limit(line[keys[0]], remarks=remarks)}
    return {key: format_limit_for_pdf(line.get(key)) for key in keys}


def printed_policies(session, tenant_id, payload) -> tuple[PrintedPolicy, ...]:
    lines = payload["line_sources"]
    versions = payload["slot_versions"]
    if not lines:
        return ()
    latest = (
        select(PolicyRevision.id)
        .where(
            PolicyRevision.tenant_id == tenant_id,
            PolicyRevision.policy_term_id == Policy.policy_term_id,
        )
        .order_by(PolicyRevision.revision_number.desc())
        .limit(1)
        .scalar_subquery()
    )
    # Read the projection version and its canonical revision in the same statement.
    # A concurrent edit must not attach a newer revision to a previously resolved row.
    expected = {pid: version for pid, version in versions.values()}
    rows = session.execute(
        select(Policy.id, Policy.version, latest).where(Policy.id.in_(expected))
    ).all()
    if {pid: version for pid, version, _ in rows} != expected:
        raise preparation_changed()
    revisions = {pid: revision for pid, _, revision in rows}
    insurers = {}
    result = []
    for slot, letter in allocate_insurer_letters(lines).items():
        line = lines[slot]
        insurer = insurers.setdefault(letter, line)
        policy_id, version = versions[slot]
        result.append(
            PrintedPolicy(
                slot=slot,
                policy_id=policy_id,
                policy_version=version,
                policy_revision_id=revisions[policy_id],
                insurer_letter=letter,
                carrier_name=insurer["carrier_name"] or "",
                naic_number=insurer["naic_number"] or "",
                policy_number=line["policy_number"],
                policy_number_key=normalize_policy_number_for_matching(line["policy_number"]),
                effective_date=line["effective_date"],
                expiration_date=line["expiration_date"],
                limits_json=printed_limits(slot, line, remarks="auto" in lines),
                # WC has no ADDL INSD cell on ACORD 25.
                addl_insd="" if slot == "wc" else line["addl_insd"],
                subr_wvd=line["subr_wvd"],
            )
        )
    return tuple(result)


def interest_roles(lines: tuple[PrintedPolicy, ...], coi_type: str) -> dict[int, str]:
    """One interest per policy even when a package supplies multiple slots."""
    roles = {}
    for line in lines:
        pid = line.policy_id
        if pid is None:
            continue
        if line.slot == "physical_damage" and coi_type == "Lienholder":
            roles[pid] = "Lienholder"
        elif line.addl_insd == "Y" and roles.get(pid) != "Lienholder":
            roles[pid] = "Additional Insured"
        else:
            roles.setdefault(pid, "Certificate Holder")
    return roles
