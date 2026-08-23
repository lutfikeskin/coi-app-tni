"""Commercial Auto reference product module."""

from .ontology import COMMERCIAL_AUTO_CONSTRAINT

__all__ = [
    "COMMERCIAL_AUTO_CONSTRAINT",
    "COMMERCIAL_AUTO_FULL_POLICY_SCHEMA",
    "COMMERCIAL_AUTO_PROFILE",
    "CommercialAutoProductProfile",
]


def __getattr__(name: str):
    if name == "COMMERCIAL_AUTO_FULL_POLICY_SCHEMA":
        from .schema import COMMERCIAL_AUTO_FULL_POLICY_SCHEMA
        return COMMERCIAL_AUTO_FULL_POLICY_SCHEMA
    if name in {"COMMERCIAL_AUTO_PROFILE", "CommercialAutoProductProfile"}:
        from .profile import COMMERCIAL_AUTO_PROFILE, CommercialAutoProductProfile
        return COMMERCIAL_AUTO_PROFILE if name == "COMMERCIAL_AUTO_PROFILE" else CommercialAutoProductProfile
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
