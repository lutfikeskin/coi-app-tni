DOCUMENT_TYPES = {
    "declarations_page": {
        "display": "Declarations Page",
        "extractable": True,
        "extraction_goal": "full_policy",
        "description": "Primary insured document showing all coverages and limits"
    },
    "renewal_declarations": {
        "display": "Renewal Declarations Page",
        "extractable": True,
        "extraction_goal": "full_policy",
        "description": "Renewal version of declarations, same structure as dec page"
    },
    "certificate_of_insurance": {
        "display": "Certificate of Insurance (COI)",
        "extractable": True,
        "extraction_goal": "coi_summary",
        "description": "ACORD 25 or similar certificate of insurance (not a memorandum)"
    },
    "memorandum": {
        "display": "Memorandum of Insurance",
        "extractable": True,
        # Shares the summary extraction/save pipeline with COIs today, but remains a
        # distinct document type (closer to declarations, typically without premium).
        "extraction_goal": "coi_summary",
        "description": (
            "Memorandum of insurance — not a COI. Closer to a declarations summary "
            "(often without premium). Distinct from certificate_of_insurance."
        ),
    },
    "quote": {
        "display": "Quote / Proposal",
        "extractable": False,
        "extraction_goal": None,
        "description": "Not a bound policy, limits may change"
    },
    "application": {
        "display": "Application",
        "extractable": True,
        "extraction_goal": "full_policy",
        "description": "Application packet with policy, premium, coverage, and schedule data"
    },
    "endorsement": {
        "display": "Endorsement",
        "extractable": True,
        "extraction_goal": "endorsement_summary",
        "description": "Policy modification, captured as metadata only"
    },
    "unknown": {
        "display": "Unknown",
        "extractable": True,
        "extraction_goal": "full_policy",
        "description": "Could not determine document type"
    }
}

EXTRACTION_GOAL_GROUPS = {
    "full_policy": ["declarations_page", "renewal_declarations", "application", "unknown"],
    # Pipeline goal name is historical; document_type still distinguishes COI vs memorandum.
    "coi_summary": ["certificate_of_insurance", "memorandum"],
    "endorsement_summary": ["endorsement"],
    "skip": ["quote"]
}


def document_type_display(document_type: str | None) -> str:
    """Human-facing label for a taxonomy document type code."""
    meta = DOCUMENT_TYPES.get(str(document_type or "").strip())
    if isinstance(meta, dict) and meta.get("display"):
        return str(meta["display"])
    if document_type:
        return str(document_type)
    return "Unknown"
