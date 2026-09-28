import logging
import math
import os
import re
from functools import lru_cache

import requests

logger = logging.getLogger(__name__)

# Values of VIN_DECODE_ENABLED that switch the NHTSA lookup off.
_FALSE_FLAG_VALUES = frozenset({"0", "false", "no", "off"})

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


def _vin_for_storage(vin):
    """Return the persisted VIN value, preserving invalid visible text for review."""
    vin_str = str(vin or "").strip().upper()
    if vin_str in NULLISH_VIN_VALUES:
        return None
    return normalize_vin(vin_str) or vin_str


@lru_cache(maxsize=512)
def _decode_vin_nhtsa_cached(vin):
    """
    Decodes VIN using the public NHTSA vPIC API.
    Returns a dict with raw NHTSA data or None if failed.
    """
    try:
        url = f"https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVin/{vin}?format=json"
        resp = requests.get(url, timeout=3)  # Fast timeout to avoid blocking

        if resp.status_code == 200:
            data = resp.json()
            results = data.get("Results", [])

            # Convert list of ValueIds/Variables to a flat dict
            info = {}
            for item in results:
                var_name = item.get("Variable")
                value = item.get("Value")
                if var_name and value:
                    info[var_name] = value
            return info or None

    except Exception as e:
        # The VIN itself is an identifier and must never reach the logs.
        logger.debug("NHTSA VIN decode failed: %s", type(e).__name__)
        return None

    return None


def vin_decode_enabled() -> bool:
    """Whether VINs may be sent to the public NHTSA vPIC API (``VIN_DECODE_ENABLED``)."""
    raw = os.getenv("VIN_DECODE_ENABLED", "true").strip().lower()
    return raw not in _FALSE_FLAG_VALUES


def decode_vin_nhtsa(vin):
    """Decode a valid VIN through NHTSA vPIC, returning None for invalid/offline cases.

    Returns None without any network call when ``VIN_DECODE_ENABLED`` is false.
    """
    if not vin_decode_enabled():
        return None
    normalized_vin = normalize_vin(vin)
    if not normalized_vin:
        return None
    return _decode_vin_nhtsa_cached(normalized_vin)


def clear_vin_decode_cache():
    """Clear the in-memory NHTSA decode cache."""
    _decode_vin_nhtsa_cached.cache_clear()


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


def sanitize_vehicle_editor_rows(rows: list) -> list:
    """Normalize vehicle numeric fields before they reach the vehicle editors."""
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        cleaned = dict(row)
        cleaned["gvw"] = parse_gvw_pounds(cleaned.get("gvw"))
        cleaned["year"] = parse_vehicle_year(cleaned.get("year"))
        out.append(cleaned)
    return out


def _vehicle_value(vehicle, field):
    if isinstance(vehicle, dict):
        return vehicle.get(field)
    return getattr(vehicle, field, None)


def format_vehicle_model_for_display(model):
    """Format decoded/extracted model for COI descriptions."""
    model_str = str(model or "").strip()
    if not model_str or model_str.lower() in ("null", "none", "n/a"):
        return ""
    if model_str.isupper():
        return model_str.title()
    return model_str


def get_vehicle_model_for_display(vehicle):
    """Return stored model, or decode VIN via NHTSA when model is missing."""
    model = format_vehicle_model_for_display(_vehicle_value(vehicle, "model"))
    if model:
        return model

    nhtsa_data = decode_vin_nhtsa(_vehicle_value(vehicle, "vin"))
    if not nhtsa_data:
        return ""
    return format_vehicle_model_for_display(nhtsa_data.get("Model"))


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
):
    """
    Refines the vehicle type based on a two-layer Chassis + Body model.
    Prioritizes NHTSA values if available, falls back to keyword matching.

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
    storage_vin = _vin_for_storage(vin)
    extracted_type = str(extracted_type) if extracted_type else ""
    extracted_chassis = str(extracted_chassis) if extracted_chassis else ""
    extracted_body = str(extracted_body) if extracted_body else ""

    gvw_int = parse_gvw_pounds(gvw) or 0

    # --- 0a. Try NHTSA Decoding (The Gold Standard) ---
    nhtsa_data = None if skip_nhtsa or not normalized_vin else decode_vin_nhtsa(normalized_vin)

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
