"""Certificates issued in the named insured's own name.

Some customers want a certificate whose holder is the insured itself. The
holder is then the policy's insured name and mailing address, never a
library company, and nothing missing from that address is filled in.
"""

from __future__ import annotations

from core.application.coi_workflow import clean_coi_text
from core.application.dto.coi import COI_HOLDER_SOURCE_INSURED, OWN_NAME_COI_TYPE
from core.application.policy_service_support import policy_contact_email

__all__ = [
    "COI_HOLDER_SOURCE_INSURED",
    "OWN_NAME_COI_TYPE",
    "insured_holder_record",
    "is_own_name",
    "validate_own_name_holder",
]


def is_own_name(holder_source: str | None) -> bool:
    return (holder_source or "").strip().lower() == COI_HOLDER_SOURCE_INSURED


def insured_holder_record(policy) -> dict[str, str]:
    """The named insured as certificate holder: its name and mailing address on the policy.

    Missing parts stay blank; ``validate_own_name_holder`` flags them for review.
    """

    def text(attr: str) -> str:
        return clean_coi_text(getattr(policy, attr, None))

    return {
        "name": text("insured_name"),
        "address": text("insured_address"),
        "city": text("insured_city"),
        "state": text("insured_state_code"),
        "zip": text("insured_zip"),
        "email": clean_coi_text(policy_contact_email(policy)),
    }


_OWN_NAME_ADDRESS_LABELS = (
    ("address", "street address"),
    ("city", "city"),
    ("state", "state"),
    ("zip", "ZIP"),
)


def validate_own_name_holder(holder: dict, coi_type: str) -> tuple[list[str], list[str]]:
    """Checks for a certificate whose holder is the named insured itself.

    The type must be Certificate Holder: the other types would list the
    insured as an additional insured or loss payee on its own policy. A
    missing address part is a warning for review; it is never filled in.
    """

    errors: list[str] = []
    warnings: list[str] = []
    if coi_type != OWN_NAME_COI_TYPE:
        errors.append(
            "A certificate in the insured's own name must use the Certificate Holder type."
        )
    missing = [
        label for field, label in _OWN_NAME_ADDRESS_LABELS if not clean_coi_text(holder.get(field))
    ]
    if missing:
        warnings.append(
            "The insured's mailing address on the policy has no "
            + ", ".join(missing)
            + "; the certificate holder box leaves it blank. Check the address before sending."
        )
    return errors, warnings
