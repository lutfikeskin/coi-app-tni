"""Commercial Auto document routing metadata and policy-text hints."""

import re

from policyextract.taxonomy import DOCUMENT_TYPES

# Extractable taxonomy goals currently served by Commercial Auto.
COMMERCIAL_AUTO_SUPPORTED_DOCUMENT_TYPES = frozenset(
    doc_type for doc_type, meta in DOCUMENT_TYPES.items() if meta.get("extractable") is not False
)


_COMMERCIAL_AUTO_DIRECT_PHRASES = (
    "commercial auto",
    "commercial automobile",
    "truckers coverage form",
    "truckers declarations",
    "trucker declarations",
    "non-trucking liability",
    "non trucking liability",
    "non-trucking auto",
    "bobtail liability",
    "bobtail coverage",
    "bobtail insurance",
    "unladen liability",
)

# Umbrella, excess, CGL, BOP, package, personal auto, cargo and workers
# compensation declarations often mention a business auto policy (for example
# in a schedule of underlying insurance), so a bare "business auto" mention is
# not a routing signal and such documents go to the classifier. Only Business
# Auto declarations or coverage-form wording counts, and only as a fallback:
# infer_policy_type_hint asks for it after every other line hint has declined
# the text. "business auto" also covers "business automobile".
_BUSINESS_AUTO_PHRASE = "business auto"

_BUSINESS_AUTO_DECLARATION_PHRASES = (
    "business auto declarations",
    "business automobile declarations",
    "business auto policy declarations",
    "business automobile policy declarations",
    "business auto coverage form",
    "business automobile coverage form",
)

_BUSINESS_AUTO_CO_SIGNAL = "covered autos"

_BUSINESS_AUTO_FALLBACK_BLOCKERS = (
    "schedule of underlying",
    "underlying insurance",
    "underlying policies",
    "excess liability",
    "follow form",
)
_UNDERLYING_POLICY_OUTBOUND_RE = r"underlying policy\s+(?:for|to)\s+"


def _has_business_auto_underlying_blocker(text: str) -> bool:
    if any(phrase in text for phrase in _BUSINESS_AUTO_FALLBACK_BLOCKERS):
        return True
    if "underlying policy" not in text:
        return False
    # Allow a Business Auto Declarations page that notes itself as an
    # "underlying policy for umbrella/excess", while still blocking excess
    # documents that list a singular "underlying policy" schedule.
    has_dec_header = any(phrase in text for phrase in _BUSINESS_AUTO_DECLARATION_PHRASES)
    if not has_dec_header:
        return True
    remainder = re.sub(_UNDERLYING_POLICY_OUTBOUND_RE, "", text)
    return "underlying policy" in remainder


_AUTO_COVERAGE_CO_SIGNALS = (
    "auto coverage part",
    "auto coverage schedule",
    "liability to others",
    "auto liability",
    "automobile liability",
)

_PERSONAL_AUTO_GUARD_PHRASES = (
    "personal auto",
    "personal automobile",
    "private passenger auto",
)


def matches_commercial_auto_policy_text(text: str) -> bool:
    """Return True when early-page text should route as commercial_auto.

    Dedicated motor-truck-cargo wording is left for the shared cargo hint so
    the historical hint order stays the same. Generic occurrences of "cargo"
    (e.g., cargo van on a personal auto policy, BOP, inland marine, or property)
    do not hijack routing as commercial_auto without explicit commercial auto
    or auto-liability co-signals.
    """
    if not text:
        return False
    if any(phrase in text for phrase in _COMMERCIAL_AUTO_DIRECT_PHRASES):
        return True
    has_auto_co_signal = any(phrase in text for phrase in _AUTO_COVERAGE_CO_SIGNALS)
    if "motor truck cargo" in text and has_auto_co_signal:
        return True
    if "motor truck cargo" in text or "motor carrier cargo" in text:
        return False
    if "motor carrier" in text:
        return True
    if any(phrase in text for phrase in _PERSONAL_AUTO_GUARD_PHRASES):
        return False
    return "cargo" in text and "cargo van" not in text and has_auto_co_signal


def matches_commercial_auto_fallback_policy_text(text: str) -> bool:
    """Return True when text no other line hint claimed reads as Business Auto.

    Runs after every line hint in infer_policy_type_hint, so a document of
    another line that mentions a business auto policy keeps its own route. A
    bare mention, or one in an underlying or excess schedule, returns False so
    the classifier decides.
    """
    if not text or _BUSINESS_AUTO_PHRASE not in text:
        return False
    if _has_business_auto_underlying_blocker(text):
        return False
    return _BUSINESS_AUTO_CO_SIGNAL in text or any(
        phrase in text for phrase in _BUSINESS_AUTO_DECLARATION_PHRASES
    )
