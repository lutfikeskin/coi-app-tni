"""Resolve the one deductible pair a lienholder certificate can display."""

from __future__ import annotations

from dataclasses import dataclass, replace

from core.application.coi_coverage_overrides import CoiCoverageFormInput
from core.application.errors import ApplicationValidationError
from policyextract.ontology.display import format_deductible


@dataclass(frozen=True)
class PhysicalDamageSelection:
    comp: str = ""
    coll: str = ""
    issue: str = ""
    scheduled: bool = False


def selected_physical_damage(policy, vehicles) -> PhysicalDamageSelection:
    """Use the policy's own vehicle foreign keys. Never take the first matching row."""
    coverages = getattr(policy, "coverages", None) or ()
    rows = [row for row in coverages if row.coverage_code in {"COMP", "COLL"}]
    policy_vehicles = getattr(policy, "vehicles", None) or ()
    # On a one-vehicle policy an unassigned row can only mean that vehicle.
    sole_id = policy_vehicles[0].id if len(policy_vehicles) == 1 else None
    if sole_id is None and any(
        row.coverage_code == "APD" and row.vehicle_id is None for row in coverages
    ):
        return PhysicalDamageSelection(
            issue="Assign each physical damage row to a vehicle in the policy before issuing a certificate.",
            scheduled=True,
        )
    if not rows:
        # Preserve explicit manual entry for policies without a deductible schedule.
        return PhysicalDamageSelection()
    if not vehicles:
        return PhysicalDamageSelection(scheduled=True)

    policy_ids = {v.id for v in policy_vehicles if v.id is not None}
    by_vehicle = {v.id: {} for v in vehicles}
    for row in rows:
        vehicle_id = sole_id if row.vehicle_id is None else row.vehicle_id
        if vehicle_id not in policy_ids:
            return PhysicalDamageSelection(
                issue="Assign each Comp and Collision row to a vehicle in the policy before issuing a certificate.",
                scheduled=True,
            )
        if vehicle_id not in by_vehicle:
            continue
        values = by_vehicle[vehicle_id]
        if row.coverage_code in values or row.deductible is None:
            return PhysicalDamageSelection(
                issue="Check duplicate or missing deductibles for the selected vehicles.",
                scheduled=True,
            )
        values[row.coverage_code] = format_deductible(row.deductible)

    if any(not values for values in by_vehicle.values()):
        return PhysicalDamageSelection(
            issue="A selected vehicle has no assigned Comp or Collision coverage. Check the policy or change the selection.",
            scheduled=True,
        )
    pairs = {(values.get("COMP", ""), values.get("COLL", "")) for values in by_vehicle.values()}
    if len(pairs) != 1:
        return PhysicalDamageSelection(
            issue="These vehicles have different coverage or deductibles. Create separate certificates for each matching group.",
            scheduled=True,
        )
    comp, coll = pairs.pop()
    return PhysicalDamageSelection(comp, coll, scheduled=True)


def resolve_lienholder_input(
    policy, vehicles, coverage: CoiCoverageFormInput
) -> CoiCoverageFormInput:
    """Recheck the selection at preview and issuance, independent of submitted defaults."""
    selected = selected_physical_damage(policy, vehicles)
    if selected.issue:
        raise ApplicationValidationError(selected.issue)
    if not selected.scheduled:
        if coverage.include_physical_damage:
            raise ApplicationValidationError(
                "Select a policy with assigned physical damage coverages."
            )
        return coverage
    return replace(coverage, comp_deductible=selected.comp, coll_deductible=selected.coll)
