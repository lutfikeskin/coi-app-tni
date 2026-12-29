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


_TRAILING_CARRIER_SUFFIX_RE = re.compile(r"(?:\s+\b(?:INS|CO|INC|LLC|LTD|ASSURANCE)\b)+$")
_DOTTED_INITIALISM_RE = re.compile(r"\b(?:[A-Z]\.){2,}")
_INSURANCE_WORD_RE = re.compile(r"\bINSURANCE\b")
_COMPANY_WORD_RE = re.compile(r"\b(?:COMPANY|CORPORATION|CORP)\b")


def _normalize_carrier_name(name):
    text = str(name or "").upper()
    text = _DOTTED_INITIALISM_RE.sub(lambda match: match.group(0).replace(".", ""), text)
    text = text.replace(".", " ").replace(",", " ")
    text = _INSURANCE_WORD_RE.sub("INS", text)
    text = _COMPANY_WORD_RE.sub("CO", text)
    return " ".join(text.split())


def _strip_carrier_suffixes(norm_name: str) -> str:
    if not norm_name:
        return ""
    stripped = _TRAILING_CARRIER_SUFFIX_RE.sub("", norm_name).strip()
    if stripped in {"INS", "CO", "INC", "LLC", "LTD", "ASSURANCE", "INS CO"}:
        return ""
    return stripped


_NORMALIZED_NAIC_MAPPINGS = tuple(
    (_normalize_carrier_name(name), naic) for name, naic in NAIC_MAPPINGS.items()
)
_EXACT_NAIC_MAPPINGS = dict(_NORMALIZED_NAIC_MAPPINGS)


def _build_unique_stem_mappings() -> dict[str, str]:
    by_stem: dict[str, set[str]] = {}
    for k_norm, naic in _NORMALIZED_NAIC_MAPPINGS:
        stem = _strip_carrier_suffixes(k_norm)
        if stem:
            by_stem.setdefault(stem, set()).add(naic)
    return {stem: next(iter(codes)) for stem, codes in by_stem.items() if len(codes) == 1}


_UNIQUE_STEM_NAIC_MAPPINGS = _build_unique_stem_mappings()


_REGISTERED_NAMES = tuple(
    (re.compile(rf"(?<!\w){re.escape(name)}(?!\w)"), code)
    for name, code in _NORMALIZED_NAIC_MAPPINGS
    if " " in name
)


def _naic_codes_for_name(name) -> set[str]:
    """Find all codes supported by a company stem or complete registered names."""
    c_norm = _normalize_carrier_name(name)
    if not c_norm:
        return set()

    exact = _EXACT_NAIC_MAPPINGS.get(c_norm)
    if exact is not None:
        return {exact}

    stem = _UNIQUE_STEM_NAIC_MAPPINGS.get(_strip_carrier_suffixes(c_norm))
    if stem is not None:
        return {stem}

    # A longer legal name does not take precedence over another named company.
    return {code for pattern, code in _REGISTERED_NAMES if pattern.search(c_norm)}


def _lookup_naic_for_name(name):
    codes = _naic_codes_for_name(name)
    return codes.pop() if len(codes) == 1 else None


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
    # A carrier brand cannot settle a conflict between two legal underwriters.
    codes = _naic_codes_for_name(underwriter_name) or _naic_codes_for_name(carrier_name)
    return codes.pop() if len(codes) == 1 else None
