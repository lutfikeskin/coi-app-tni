"""Partial masking of personal identifiers in tool results the model reads.

The model gets enough to tell records apart and to talk about them: the last
6 characters of a VIN (``…LH1234``), an email's first character and domain
(``j…@example.com``) and a phone number's last 4 digits (``…0100``). Full
values stay on the customer and policy pages that the answer links to.

Masking changes only what the model sees. Searches run on what the person
typed, and server-side actions (COI generation, Gmail drafts, Bitrix
comments) read recipients and records from the database, never from the
model. Driver license numbers are never sent at all.

``core.telemetry`` redacts values for logs by hashing them; this module keeps
a recognizable part instead, because the model has to refer to the record.
"""

from __future__ import annotations

import re
from typing import Any

MASK = "…"

# Any address, internationalized ones included (josé@example.com,
# 用户@例子.公司): a local part of word characters and . % + -, and a dotted
# domain of word characters and hyphens. Anything else (/ | , ; spaces) ends an
# address, so joined addresses are masked one by one. It starts only where a
# local part starts (the lookbehind), so a long run without an "@" is scanned
# once, not once per position.
_EMAIL = re.compile(r"(?<![\w.%+-])([\w.%+-])[\w.%+-]*@([\w-]+(?:\.[\w-]+)+)")
# Address forms the pattern above leaves out: a quoted local part
# ("John Doe"@example.com) and a domain literal (ops@[192.0.2.1]). Both are
# bounded, so they stay linear.
_QUOTED_OR_LITERAL = re.compile(
    r'"[^"\r\n]{1,64}"@(?P<domain>[\w-]+(?:\.[\w-]+)+|\[[^\]\s]{1,64}\])'
    r"|(?<![\w.%+-])[\w.%+-]{1,64}@(?P<literal>\[[^\]\s]{1,64}\])"
)
# A VIN in free text: 17 characters without I, O or Q (letters and digits
# both present, checked after the match so the pattern stays linear).
_VIN = re.compile(r"\b[A-HJ-NPR-Z0-9]{17}\b", re.IGNORECASE)

_VIN_WORDS = frozenset({"vin", "vins"})
_EMAIL_WORDS = frozenset({"email", "emails"})
_PHONE_WORDS = frozenset({"phone", "phones", "mobile", "cell", "fax", "telephone"})
_LICENSE_WORDS = frozenset({"license", "licence"})


def mask_vin(value: Any) -> Any:
    """``1FUJHHDR0LLLH1234`` -> ``…LH1234``. Empty values stay as they are."""

    if value is None or value == "":
        return value
    text = "".join(str(value).split())
    return f"{MASK}{text[-6:]}"


def _email(match: re.Match[str]) -> str:
    return f"{match.group(1)}{MASK}@{match.group(2)}"


def _other_address(match: re.Match[str]) -> str:
    domain = match.group("domain")
    return f"{MASK}@{domain}" if domain and not domain.startswith("[") else f"{MASK}@[{MASK}]"


def _mask_addresses(text: str) -> str:
    return _EMAIL.sub(_email, _QUOTED_OR_LITERAL.sub(_other_address, text))


def mask_email(value: Any) -> Any:
    """``jane@example.com`` -> ``j…@example.com``; text that is not an address is hidden."""

    if value is None or value == "":
        return value
    text = str(value)
    masked = _mask_addresses(text)
    return masked if masked != text else MASK


def mask_phone(value: Any) -> Any:
    """``+1 555 0100`` -> ``…0100``; four digits or fewer are hidden entirely."""

    if value is None or value == "":
        return value
    digits = re.sub(r"\D", "", str(value))
    return f"{MASK}{digits[-4:]}" if len(digits) > 4 else MASK


def _vin_in_text(match: re.Match[str]) -> str:
    token = match.group(0)
    if token.isdigit() or token.isalpha():
        return token
    return mask_vin(token)


def _is_number_field(key: Any) -> bool:
    return "number" in set(re.split(r"[^a-z0-9]+", str(key).lower()))


def mask_text(value: Any, *, vins: bool = False) -> Any:
    """Mask email addresses (and, with ``vins``, VINs) inside free text.

    Walks lists and dicts. VIN matching is opt-in: it is meant for free text
    such as CRM comments, where a 17-character policy number is unlikely.
    """

    if isinstance(value, str):
        masked = _mask_addresses(value)
        return _VIN.sub(_vin_in_text, masked) if vins else masked
    if isinstance(value, dict):
        # A field named as a number (policy_number, crm_number) holds a policy
        # number, which can be 17 mixed characters: never VIN-mask it.
        return {
            key: mask_text(item, vins=vins and not _is_number_field(key))
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [mask_text(item, vins=vins) for item in value]
    return value


def field_kind(key: Any) -> str | None:
    """``vin``, ``email``, ``phone`` or ``license`` when a field name says so."""

    if not key:
        return None
    words = set(re.split(r"[^a-z0-9]+", str(key).lower()))
    if words & _VIN_WORDS:
        return "vin"
    if words & _EMAIL_WORDS:
        return "email"
    if words & _PHONE_WORDS:
        return "phone"
    if words & _LICENSE_WORDS:
        return "license"
    return None


_MASKERS = {"vin": mask_vin, "email": mask_email, "phone": mask_phone}


def mask_fields(value: Any, key: Any = None) -> Any:
    """Mask values by field name, through nested dicts and lists.

    ``vehicle_vin``, ``contact_email`` or ``primary_phone`` values are masked;
    license fields are dropped from dicts and hidden when they stand alone.
    """

    if isinstance(value, dict):
        return {
            name: mask_fields(item, name)
            for name, item in value.items()
            if field_kind(name) != "license"
        }
    if isinstance(value, (list, tuple)):
        return [mask_fields(item, key) for item in value]
    kind = field_kind(key)
    if kind is None or value is None or value == "" or isinstance(value, bool):
        return value
    if kind == "license":
        return MASK
    return _MASKERS[kind](value)
