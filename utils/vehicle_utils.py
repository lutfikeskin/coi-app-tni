"""Vehicle helpers for the application: NHTSA vPIC decoding, editors and display.

VIN normalization, GVW and model-year parsing and the vehicle-type refinement live
in policyextract._util.vehicle and are re-exported here for compatibility.
Remove in Milestone 9 of the extraction library ExecPlan.

NHTSA decoding is a network call, so it stays here. refine_vehicle_type in this
module keeps its signature and passes decode_vin_nhtsa to the library function as
the VIN decoder.
"""

import logging
import os
from functools import lru_cache

import requests

from policyextract._util.vehicle import (
    CAB_CHASSIS_KEYWORDS,
    CARGO_VAN_KEYWORDS,
    M2_PATTERN,
    NULLISH_VIN_VALUES,
    VIN_PATTERN,
    WMI_MAP,
    normalize_vin,
    parse_gvw_pounds,
    parse_vehicle_year,
    vin_for_storage,
)
from policyextract._util.vehicle import refine_vehicle_type as _refine_vehicle_type

__all__ = [
    "CAB_CHASSIS_KEYWORDS",
    "CARGO_VAN_KEYWORDS",
    "M2_PATTERN",
    "NULLISH_VIN_VALUES",
    "VIN_PATTERN",
    "WMI_MAP",
    "clear_vin_decode_cache",
    "decode_vin_nhtsa",
    "format_vehicle_model_for_display",
    "get_vehicle_model_for_display",
    "normalize_vin",
    "parse_gvw_pounds",
    "parse_vehicle_year",
    "refine_vehicle_type",
    "sanitize_vehicle_editor_rows",
    "vin_decode_enabled",
    "vin_for_storage",
]

logger = logging.getLogger(__name__)

# Values of VIN_DECODE_ENABLED that switch the NHTSA lookup off.
_FALSE_FLAG_VALUES = frozenset({"0", "false", "no", "off"})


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
    """Refine the vehicle type, enriched by an NHTSA vPIC decode unless ``skip_nhtsa``.

    The logic lives in ``policyextract._util.vehicle.refine_vehicle_type``, which
    makes no network calls. This wrapper passes ``decode_vin_nhtsa`` (looked up at
    call time, so patches of it apply) as the decoder.
    """
    return _refine_vehicle_type(
        year,
        make,
        model,
        vin,
        extracted_type,
        extracted_chassis,
        extracted_body,
        gvw,
        skip_nhtsa=skip_nhtsa,
        decode_vin=decode_vin_nhtsa,
    )
