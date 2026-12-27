"""NAIC code normalization and the local carrier-name NAIC registry."""

import re

NULLISH_NAIC_VALUES = {"", "NULL", "NONE", "N/A", "NA", "NAN", "-"}

NAIC_MAPPINGS = {
    "PROGRESSIVE": "24260",
    "PROGRESSIVE CASUALTY INS CO": "24260",
    "PROGRESSIVE AMERICAN INS CO": "24252",
    "PROGRESSIVE SPECIALTY INS CO": "32786",
    "PROGRESSIVE SOUTHEASTERN INS CO": "38784",
    "PROGRESSIVE NORTHERN INS CO": "38628",
    "PROGRESSIVE PREFERRED INS CO": "37834",
    "PROGRESSIVE MAX INS CO": "24279",
    "PROGRESSIVE COUNTY MUTUAL INS CO": "29203",
    "PROGRESSIVE HALCYON INS CO": "16322",
    "PROGRESSIVE GULF INS CO": "42412",
    "PROGRESSIVE NORTHWESTERN INS CO": "42919",
    "PROGRESSIVE CLASSIC INS CO": "42994",
    "PROGRESSIVE BAYSIDE INS CO": "17350",
    "UNITED FINANCIAL CASUALTY CO": "11770",
    "NATIONAL CONTINENTAL INS CO": "10243",
    "PROGRESSIVE MOUNTAIN INS CO": "35190",
    "MOUNTAIN LAUREL ASSURANCE CO": "44180",
    "PROGRESSIVE PREMIER INS CO OF ILLINOIS": "21735",
    "PROGRESSIVE UNIVERSAL INS CO": "21727",
    "PROGRESSIVE WEST INS CO": "27804",
    "MARATHON INS CO": "37605",
    "PROGRESSIVE PALOVERDE INS CO": "44695",
    "PROGRESSIVE HAWAII INS CO": "10067",
    "PROGRESSIVE NORTHEASTERN INS CO": "10042",
    "PROGRESSIVE SECURITY INS CO": "10050",
    "PROGRESSIVE INDEMNITY INS CO": "10051",
    "PREFERRED CONSUMERS INS CO": "10194",
    "PROG AUTO PRO INS CO": "10192",
    "PROGRESSIVE EXPRESS INS CO": "10193",
    "PROGRESSIVE VALUE INS CO": "10053",
    "PROGRESSIVE MICHIGAN INS CO": "10187",
    "PROGRESSIVE CHOICE INS CO": "44288",
    "PROGRESSIVE HOME INS CO": "11851",
    "DRIVE NEW JERSEY INSURANCE CO": "12299",
    "PROGRESSIVE FREEDOM INS CO": "12302",
    "PROGRESSIVE GARDEN STATE INS CO": "12301",
    "GEICO": "37923",
    "GOVERNMENT EMPLOYEES INSURANCE COMPANY": "22063",  # General GEICO NAIC just in case
    "GEICO GENERAL INSURANCE COMPANY": "35882",
    "GEICO INDEMNITY COMPANY": "22055",
    "GEICO CASUALTY COMPANY": "41491",
}


def _clean_naic_text(value) -> str:
    if value is None:
        return ""
    return str(value).strip()


def is_blank_naic(value) -> bool:
    """Return True when a NAIC input is absent, blank, or a nullish placeholder."""
    return _clean_naic_text(value).upper() in NULLISH_NAIC_VALUES


def normalize_naic(value):
    """Return a canonical 5-digit NAIC code, or None when invalid/missing."""
    text = _clean_naic_text(value)
    if text.upper() in NULLISH_NAIC_VALUES:
        return None
    return text if re.fullmatch(r"\d{5}", text) else None


def _normalize_carrier_name(name):
    return (
        str(name or "")
        .upper()
        .replace("INSURANCE", "INS")
        .replace("COMPANY", "CO")
        .replace("CORP", "CO")
        .replace(".", "")
        .replace(",", "")
        .strip()
    )


_NORMALIZED_NAIC_MAPPINGS = tuple(
    (_normalize_carrier_name(name), naic) for name, naic in NAIC_MAPPINGS.items()
)
_FUZZY_NAIC_MAPPINGS = tuple(
    sorted(_NORMALIZED_NAIC_MAPPINGS, key=lambda item: len(item[0]), reverse=True)
)


def _lookup_naic_for_name(name):
    """Resolve a carrier/underwriter name from the local NAIC registry."""
    c_norm = _normalize_carrier_name(name)
    if not c_norm:
        return None

    for k_norm, v in _NORMALIZED_NAIC_MAPPINGS:
        if k_norm == c_norm:
            return v

    for k_norm, v in _FUZZY_NAIC_MAPPINGS:
        if k_norm in c_norm or c_norm in k_norm:
            return v
    return None


def resolve_naic_number(explicit_naic=None, carrier_name=None, underwriter_name=None):
    """Resolve NAIC from explicit value, or underwriter/carrier only when explicit is blank.

    A non-empty malformed explicit NAIC (such as ``"123"``) is never silently replaced
    by a fuzzy carrier-name lookup; callers receive ``None`` so validation can flag the
    bad explicit identifier instead of substituting another carrier's NAIC.
    """
    explicit = normalize_naic(explicit_naic)
    if explicit:
        return explicit
    if not is_blank_naic(explicit_naic):
        return None
    return _lookup_naic_for_name(underwriter_name) or _lookup_naic_for_name(carrier_name)
