"""Commercial Auto document routing metadata and policy-text hints."""

from core.document_taxonomy import DOCUMENT_TYPES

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

# "Business auto" also covers "business automobile". Umbrella, CGL, BOP and
# package declarations often mention a business auto policy (for example in a
# schedule of underlying insurance), so the phrase only counts when none of
# these other lines' declaration phrases is present. Those documents then fall
# through to their own line hints in infer_policy_type_hint.
_BUSINESS_AUTO_PHRASE = "business auto"

_OTHER_LINE_DECLARATION_PHRASES = (
    "umbrella",
    "schedule of underlying",
    "commercial general liability",
    "general liability coverage part",
    "general liability coverage form",
    "cgl declarations",
    "commercial package policy",
    "commercial package declarations",
    "businessowners policy",
    "business owners policy",
    "businessowner policy",
)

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
    if _BUSINESS_AUTO_PHRASE in text and not any(
        phrase in text for phrase in _OTHER_LINE_DECLARATION_PHRASES
    ):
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
