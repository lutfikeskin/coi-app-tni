"""Coverage identities that require an explicit vehicle on an auto policy."""

from __future__ import annotations

# A trailer interchange agreement can apply across the fleet. Do not infer
# vehicle scope from the physical_damage family or a substring such as COLL.
VEHICLE_REQUIRED_CODES = frozenset(
    {"APD", "COMP", "COLL", "GAP", "COLL_WAIVER", "TOWING_STORAGE", "RENTAL", "TOWING"}
)
