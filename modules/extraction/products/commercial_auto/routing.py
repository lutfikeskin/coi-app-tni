"""Commercial Auto document routing metadata and policy-text hints."""

from core.document_taxonomy import DOCUMENT_TYPES

# Extractable taxonomy goals currently served by Commercial Auto.
COMMERCIAL_AUTO_SUPPORTED_DOCUMENT_TYPES = frozenset(
    doc_type
    for doc_type, meta in DOCUMENT_TYPES.items()
    if meta.get("extractable") is not False
)


def matches_commercial_auto_policy_text(text: str) -> bool:
    """Return True when early-page text should route as commercial_auto.

    Dedicated motor-truck-cargo wording is left for the shared cargo hint so
    the historical hint order stays the same.
    """
    if not text:
        return False
    if "commercial auto" in text or "commercial automobile" in text:
        return True
    if "motor truck cargo" in text and (
        "auto coverage part" in text
        or "auto coverage schedule" in text
        or "liability to others" in text
    ):
        return True
    if "motor truck cargo" in text or "motor carrier cargo" in text:
        return False
    if "motor carrier" in text:
        return True
    if "cargo" in text:
        return True
    return False
