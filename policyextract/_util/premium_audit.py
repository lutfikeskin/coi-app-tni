"""Plausibility check of a commercial auto premium against the fleet size."""

from policyextract._util.text import parse_currency
from policyextract.registry.capabilities import PREMIUM_FLEET_AUDIT, has_capability

PREMIUM_PER_VEHICLE_FLOOR = 800
PREMIUM_PER_VEHICLE_CEILING = 25000


def audit_premium_vs_fleet(
    premium_str: str | None,
    vehicle_count: int | None,
    policy_type: str,
) -> dict:
    if not has_capability(policy_type, PREMIUM_FLEET_AUDIT):
        return {"flag": "SKIP", "confidence": "high", "reason": "not commercial auto"}

    premium = parse_currency(premium_str) if premium_str else None

    if not premium or not vehicle_count or vehicle_count <= 0:
        return {
            "flag": "MISSING_DATA",
            "confidence": "low",
            "reason": "missing premium or vehicle count",
        }

    per_vehicle = premium / vehicle_count

    if per_vehicle < PREMIUM_PER_VEHICLE_FLOOR:
        return {
            "flag": "POSSIBLE_INSTALLMENT",
            "confidence": "low",
            "per_vehicle": round(per_vehicle, 2),
            "reason": (
                f"Premium of ${premium:,.0f} / {vehicle_count} vehicles "
                f"= ${per_vehicle:,.0f}/vehicle, below ${PREMIUM_PER_VEHICLE_FLOOR} floor. "
                "Likely an installment amount, not annual."
            ),
        }

    if per_vehicle > PREMIUM_PER_VEHICLE_CEILING:
        return {
            "flag": "UNUSUALLY_HIGH",
            "confidence": "low",
            "per_vehicle": round(per_vehicle, 2),
            "reason": (
                f"Premium of ${per_vehicle:,.0f}/vehicle is unusually high. "
                "Verify it's not a misread."
            ),
        }

    return {
        "flag": "PLAUSIBLE",
        "confidence": "high",
        "per_vehicle": round(per_vehicle, 2),
    }
