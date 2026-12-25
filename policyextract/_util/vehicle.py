"""VIN normalization, GVW and model-year parsing, and vehicle-type refinement.

Nothing here reaches the network. NHTSA VIN decoding stays with the host, which
may pass its decoder to ``refine_vehicle_type``.
"""

import math
import re
from collections.abc import Callable, Mapping
from typing import Any

NULLISH_VIN_VALUES = {"", "NULL", "NONE", "N/A", "NA", "NAN", "-"}
VIN_PATTERN = re.compile(r"^[A-HJ-NPR-Z0-9]{17}$", re.IGNORECASE)

# Comprehensive WMI Map (World Manufacturer Identifier)
WMI_MAP = {
    "1FT": "Ford",
    "1FD": "Ford",
    "2FT": "Ford",
    "3FT": "Ford",
    "1F0": "Ford",
    "1FM": "Ford",
    "1GT": "GMC",
    "1GD": "GMC",
    "1GC": "Chevrolet",
    "1GB": "Chevrolet",
    "1HT": "International",
    "1M1": "Mack",
    "1M2": "Mack",
    "1M3": "Mack",
    "1M4": "Mack",
    "1NP": "Peterbilt",
    "2NP": "Peterbilt",
    "1NK": "Kenworth",
    "2NK": "Kenworth",
    "1XK": "Kenworth",
    "1XP": "Peterbilt",
    "2WK": "Western Star",
    "3AL": "Freightliner",
    "1FV": "Freightliner",
    "1FU": "Freightliner",
    "2FV": "Freightliner",
    "2FU": "Freightliner",
    "3WK": "Kenworth",
    "3XP": "Peterbilt",
    "4V1": "Volvo",
    "4V2": "Volvo",
    "4V4": "Volvo",
    "4V5": "Volvo",
    "5PV": "Hino",
    "JNK": "Hino",
    "JH4": "Hino",
    "JA3": "Mitsubishi Fuso",
    "JL5": "Mitsubishi Fuso",
    "JAL": "Isuzu",
    "JAA": "Isuzu",
    "4KL": "Isuzu",  # NPR often 4KL
}

# --- KNOWN CARGO VAN MODELS ---
# These are always Cargo Van regardless of anything else
CARGO_VAN_KEYWORDS = [
    "TRANSIT",
    "SPRINTER",
    "PROMASTER",
    "PROMSTR",
    "PM2500",
    "PM3500",
    "PM 2500",
    "PM 3500",
    "PROMASTER 2500",
    "PROMASTER 3500",
    "PROMASTER2500",
    "PROMASTER3500",
    "NV 2500",
    "NV 3500",
    "NV2500",
    "NV3500",  # Nissan NV
    "METRIS",  # Mercedes Metris
    "SAVANA",
    "ECONOLINE",
    "EXPRESS",
    "E-350",
    "E350",  # Ford E-Series vans (non-cutaway)
    "CARGO VAN",
]

# --- MEDIUM/HEAVY DUTY CHASSIS INDICATORS ---
# These are Cab Chassis / Straight Truck platforms — never "Box Truck"
CAB_CHASSIS_KEYWORDS = [
    # Ford Medium Duty
    "F-450",
    "F-550",
    "F-650",
    "F-750",
    "F450",
    "F550",
    "F650",
    "F750",
    # Isuzu
    "NPR",
    "NQR",
    "NRR",
    # International
    "4300",
    "4400",
    "DURASTAR",
    "MV607",
    "MV607",
    # Morgan Olson (Stepvans)
    "MT45",
    "MT55",
    # Freightliner Medium Duty
    "M2 106",
    "M2 112",
    "M2106",
    "M2112",
    "108SD",
    "114SD",
    # Hino
    "HINO",
    # E-Series cutaways
    "E-450",
    "E-550",
    "E450",
    "E550",
    # NHTSA body class tags
    "INCOMPLETE",
    "CAB CHASSIS",
    "CHASSIS CAB",
    "TRUCK - CAB",
]

# Regex for standalone "M2" (e.g. "M2" but not "PM2500" or "RAM2500")
M2_PATTERN = re.compile(r"(?<![A-Z])M2(?!\d{3})", re.IGNORECASE)


def normalize_vin(vin):
    """Return a canonical VIN, or None when the value is not a valid VIN."""
    vin_str = str(vin or "").strip().upper()
    if vin_str in NULLISH_VIN_VALUES:
        return None
    if not VIN_PATTERN.fullmatch(vin_str):
        return None
    return vin_str


def vin_for_storage(vin):
    """Return the persisted VIN value, preserving invalid visible text for review."""
    vin_str = str(vin or "").strip().upper()
    if vin_str in NULLISH_VIN_VALUES:
        return None
    return normalize_vin(vin_str) or vin_str


# ISO 3779 / 49 CFR 565 VIN check-digit transliteration and position weights.
_VIN_TRANSLITERATION: dict[str, int] = {
    **{str(digit): digit for digit in range(10)},
    "A": 1,
    "B": 2,
    "C": 3,
    "D": 4,
    "E": 5,
    "F": 6,
    "G": 7,
    "H": 8,
    "J": 1,
    "K": 2,
    "L": 3,
    "M": 4,
    "N": 5,
    "P": 7,
    "R": 9,
    "S": 2,
    "T": 3,
    "U": 4,
    "V": 5,
    "W": 6,
    "X": 7,
    "Y": 8,
    "Z": 9,
}
_VIN_WEIGHTS: tuple[int, ...] = (8, 7, 6, 5, 4, 3, 2, 10, 0, 9, 8, 7, 6, 5, 4, 3, 2)
_VIN_REPEATED_RUN_RE = re.compile(r"(.)\1{9,}")
_SYNTHETIC_PLACEHOLDER_VINS = frozenset(
    {
        "01234567890123456",
        "12345678901234567",
        "ABCDEFGHJKLMNPRST",
    }
)


def vin_check_digit(vin: Any) -> str | None:
    """Compute the ISO 3779 check digit ('0'-'9' or 'X') for a valid 17-char VIN."""
    normalized = normalize_vin(vin)
    if normalized is None:
        return None
    total = sum(
        _VIN_TRANSLITERATION[char] * weight
        for char, weight in zip(normalized, _VIN_WEIGHTS, strict=True)
    )
    remainder = total % 11
    return "X" if remainder == 10 else str(remainder)


def is_valid_vin_check_digit(vin: Any) -> bool:
    """Return True when ``vin`` is a 17-char VIN whose 9th char matches ISO 3779."""
    normalized = normalize_vin(vin)
    if normalized is None:
        return False
    expected = vin_check_digit(normalized)
    return expected is not None and normalized[8] == expected


def is_synthetic_repeating_vin(vin: Any) -> bool:
    """Detect synthetic repeating/placeholder VINs (e.g. ``11111111111111111``).

    Any 17 identical digits mathematically satisfies ISO 3779 because the sum of
    weights is 89 (1 mod 11), so repeating/placeholder patterns are flagged
    separately for observe-only quality monitoring.
    """
    normalized = normalize_vin(vin)
    if normalized is None:
        return False
    if normalized in _SYNTHETIC_PLACEHOLDER_VINS:
        return True
    if len(set(normalized)) <= 2:
        return True
    return bool(_VIN_REPEATED_RUN_RE.search(normalized))


def inspect_vin_quality(vin: Any) -> dict[str, Any]:
    """Return privacy-safe observe-only VIN quality flags without echoing the VIN."""
    normalized = normalize_vin(vin)
    if normalized is None:
        return {
            "valid_format": False,
            "check_digit_valid": None,
            "synthetic_repeating": False,
        }
    return {
        "valid_format": True,
        "check_digit_valid": is_valid_vin_check_digit(normalized),
        "synthetic_repeating": is_synthetic_repeating_vin(normalized),
    }


_GVW_MIN_LBS = 500
_GVW_MAX_LBS = 100_000
_GVWR_RANGE_LB_RE = re.compile(
    r"([\d,]+)\s*-\s*([\d,]+)\s*lb",
    re.IGNORECASE,
)
_GVWR_SINGLE_LB_RE = re.compile(
    r"([\d,]+)\s*lb",
    re.IGNORECASE,
)


def _coerce_bounded_int(value, *, min_val: int, max_val: int) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        parsed = value
    elif isinstance(value, float):
        if math.isnan(value):
            return None
        parsed = int(value)
    else:
        text = str(value).strip()
        if not text or text.upper() in NULLISH_VIN_VALUES:
            return None
        digits_only = re.sub(r"[^\d]", "", text)
        if not digits_only:
            return None
        try:
            parsed = int(digits_only)
        except (ValueError, OverflowError):
            return None
    if min_val <= parsed <= max_val:
        return parsed
    return None


def _coerce_gvw_int(value) -> int | None:
    return _coerce_bounded_int(value, min_val=_GVW_MIN_LBS, max_val=_GVW_MAX_LBS)


def parse_gvw_pounds(value) -> int | None:
    """Parse GVW/GVWR text into a sane pound value for storage and UI editors."""
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return _coerce_gvw_int(value)

    text = str(value).strip()
    if not text or text.upper() in NULLISH_VIN_VALUES:
        return None

    range_match = _GVWR_RANGE_LB_RE.search(text)
    if range_match:
        return _coerce_gvw_int(range_match.group(1))

    single_match = _GVWR_SINGLE_LB_RE.search(text)
    if single_match:
        return _coerce_gvw_int(single_match.group(1))

    return _coerce_gvw_int(text)


_VEHICLE_YEAR_MIN = 1900
_VEHICLE_YEAR_MAX = 2030


def parse_vehicle_year(value) -> int | None:
    """Parse a model year into a sane integer for storage and UI editors."""
    return _coerce_bounded_int(
        value,
        min_val=_VEHICLE_YEAR_MIN,
        max_val=_VEHICLE_YEAR_MAX,
    )


def _no_vin_decode(vin):
    """Offline default for ``refine_vehicle_type``: never decode."""
    return


def refine_vehicle_type(
    year,
    make,
    model,
    vin,
    extracted_type=None,
    extracted_chassis=None,
    extracted_body=None,
    gvw=None,
    *,
    skip_nhtsa: bool = False,
    decode_vin: Callable[[str], Mapping[str, Any] | None] = _no_vin_decode,
):
    """
    Refines the vehicle type based on a two-layer Chassis + Body model.
    Prioritizes NHTSA values if available, falls back to keyword matching.

    ``decode_vin`` turns a normalized VIN into a flat NHTSA vPIC result
    (Variable -> Value) or None. The default never decodes, because the library
    makes no network calls; a host that wants NHTSA enrichment passes its own
    decoder, which is called at the same point as before the move.

    Priority Order (Recomposition):
    1. Trailer
    2. Tractor
    3. Cab Chassis (medium/heavy duty) → always "Straight Truck"
    4. Cargo Van
    5. Box body on light-duty/unknown chassis → "Box Truck"
    6. Other body types (Dump, Tow, Flatbed)
    7. Pickup
    8. Passenger
    """
    make = str(make).upper() if make else ""
    model = str(model).upper() if model else ""
    normalized_vin = normalize_vin(vin)
    storage_vin = vin_for_storage(vin)
    extracted_type = str(extracted_type) if extracted_type else ""
    extracted_chassis = str(extracted_chassis) if extracted_chassis else ""
    extracted_body = str(extracted_body) if extracted_body else ""

    gvw_int = parse_gvw_pounds(gvw) or 0

    # --- 0a. Try NHTSA Decoding (The Gold Standard) ---
    nhtsa_data = None if skip_nhtsa or not normalized_vin else decode_vin(normalized_vin)

    nhtsa_gvwr = 0
    if nhtsa_data:
        # Override basic info if valid
        n_make = nhtsa_data.get("Make", "").upper()
        n_model = nhtsa_data.get("Model", "").upper()
        n_body_class = nhtsa_data.get("Body Class", "").upper()

        if n_make:
            make = n_make
        if n_model:
            model = n_model

        # Inject NHTSA Body Class into our text search for downstream logic
        extracted_type += f" {n_body_class}"

        nhtsa_gvwr = parse_gvw_pounds(nhtsa_data.get("Gross Vehicle Weight Rating From", "")) or 0

    # Use the best GVW we have
    effective_gvw = max(gvw_int, nhtsa_gvwr)

    # --- 0b. WMI Fixup (Fallback) ---
    if not make and normalized_vin:
        wmi = normalized_vin[:3]
        wmi_val = WMI_MAP.get(wmi)
        if wmi_val:
            make = wmi_val.upper()

    text = f"{make} {model} {extracted_type} {extracted_chassis} {extracted_body}".upper()

    # --- 1. BODY DETECTION (Upfits/Brands) ---
    body = None
    if any(
        x in text
        for x in [
            "BOX",
            "CUBE",
            "DRY VAN",
            "VAN BODY",
            "MORGAN",
            "SUPREME",
            "KIDRON",
            "UTILIMASTER",
        ]
    ):
        body = "Box"
    elif any(x in text for x in ["FLATBED", "STAKE", "PLATFORM", "KNAPHEIDE"]):
        body = "Flatbed"
    elif "DUMP" in text:
        body = "Dump"
    elif any(x in text for x in ["WRECKER", "TOW"]):
        body = "Tow"
    elif "REFER" in text or "REEFER" in text or "REFRIG" in text:
        body = "Refrigerated"

    # --- 2. CHASSIS DETECTION ---
    chassis = None

    # A. Trailers
    if any(x in text for x in ["TRAILER", "UTIL", "STRICK", "WABASH", "GREAT DANE"]):
        chassis = "Trailer"

    # B. Tractors (check before medium-duty to avoid false matches)
    elif any(
        x in text
        for x in [
            "CASCADIA",
            "T680",
            "VNL",
            "PROSTAR",
            "LT625",
            "VNL860",
            "389",
            "579",
            "TRUCK-TRACTOR",
            "TRUCK TRACTOR",
        ]
    ):
        chassis = "Tractor"

    # C. Cargo Vans — MUST run before Pickup to prevent "RAM" in "PROMASTER" matching Pickup
    elif any(x in text for x in CARGO_VAN_KEYWORDS):
        # Critical Cutaway detection
        # Note: NHTSA often says "Truck - Cab Chassis" explicitly for cutaways
        if any(
            x in text
            for x in [
                "CUTAWAY",
                "CAB CHASSIS",
                "CHASSIS CAB",
                "DRW",
                "INCOMPLETE CHASSIS",
                "TRUCK - CAB",
            ]
        ):
            chassis = "Cab Chassis"
        else:
            chassis = "Cargo Van"

    # D. Medium/Heavy Duty Cab Chassis — these are always Straight Trucks
    elif any(x in text for x in CAB_CHASSIS_KEYWORDS) or M2_PATTERN.search(text):
        chassis = "Cab Chassis"

    # E. Pickups
    elif any(
        x in text
        for x in [
            "F-150",
            "F-250",
            "F-350",
            "F150",
            "F250",
            "F350",
            "SILVERADO",
            "SIERRA",
            "RAM ",
            "RAM\t",
            "PICKUP",
        ]
    ):
        chassis = "Pickup"

    # F. Passenger
    elif any(x in text for x in ["SEDAN", "SUV", "EXPLORER", "JEEP", "TESLA", "CAMRY", "COUPE"]):
        chassis = "Passenger"

    # --- 2b. GVW OVERRIDE ---
    # If GVW >= 10,001 lbs and we didn't detect a specific chassis, force Cab Chassis
    # (FHWA Class 3+ is a medium-duty commercial vehicle, never a "Box Truck")
    if effective_gvw >= 10001 and chassis not in ("Trailer", "Tractor", "Cab Chassis"):
        chassis = "Cab Chassis"

    # --- 3. RECOMPOSITION ---
    # KEY FIX: Cab Chassis (medium/heavy-duty) ALWAYS produces "Straight Truck",
    # regardless of body type. Only light-duty/unknown chassis + box body = "Box Truck".
    final_type = "Truck"  # Default for commercial safety

    if chassis == "Trailer":
        final_type = "Trailer"
    elif chassis == "Tractor":
        final_type = "Tractor"
    elif chassis == "Cab Chassis":
        # Medium/heavy-duty platform — always "Straight Truck" regardless of body
        final_type = "Straight Truck"
    elif chassis == "Cargo Van":
        final_type = "Cargo Van"
    elif body == "Box":
        # Only light-duty or unknown chassis with box body
        final_type = "Box Truck"
    elif body == "Dump":
        final_type = "Dump Truck"
    elif body == "Tow":
        final_type = "Tow Truck"
    elif body == "Flatbed":
        final_type = "Flatbed Truck"
    elif body == "Refrigerated":
        final_type = "Refrigerated Truck"
    elif chassis == "Pickup":
        final_type = "Pickup"
    elif chassis == "Passenger":
        final_type = "Private Passenger Auto"
    # Fallback for generic makes without chassis match -> Truck
    elif any(x in make for x in ["RAM", "FORD", "GMC", "CHEVROLET"]):
        final_type = "Truck"

    return {
        "chassis": chassis,
        "body": body,
        "final_type": final_type,
        "make": make,  # Enriched/Normed
        "model": model,  # Enriched/Normed
        "vin": storage_vin,
        "gvw": effective_gvw if effective_gvw else None,
    }
