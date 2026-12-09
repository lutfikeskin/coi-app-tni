"""Pure redaction helpers for logs, telemetry and audit metadata."""

from __future__ import annotations

import hashlib
import hmac
import re
from collections.abc import Callable
from typing import Any

SENSITIVE_KEYS = {
    "api_key",
    "gemini_api_key",
    "password",
    "secret",
    "token",
    "access_token",
    "refresh_token",
    "policy_number",
    "policy_no",
    "vin",
    "insured_name",
    "business_name",
    "holder_name",
    "address",
    "insured_address",
    "email",
    "primary_email",
    "bitrix_contact_email",
    "bitrix_sales_manager_name",
    "bitrix_responsible_agent_name",
    "phone",
    "primary_phone",
    "license_number",
    "contact_name",
    "first_name",
    "last_name",
    "phones",
    "emails",
}

EMAIL_RE = re.compile(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", re.IGNORECASE)
PHONE_RE = re.compile(r"\b(?:\+?1[-.\s]*)?(?:\(?\d{3}\)?[-.\s]*)\d{3}[-.\s]*\d{4}\b")
VIN_RE = re.compile(r"\b[A-HJ-NPR-Z0-9]{17}\b", re.IGNORECASE)
API_KEY_RE = re.compile(r"\b(?:AIza[0-9A-Za-z\-_]{20,}|[A-Za-z0-9_\-]{32,})\b")
POLICY_LIKE_RE = re.compile(
    r"\b(?=[A-Z0-9-]*\d)(?=[A-Z0-9-]*[A-Z])[A-Z0-9][A-Z0-9-]{5,}\b",
    re.IGNORECASE,
)
# Numeric identifiers (policy, account or claim numbers), whole or split into
# groups by dashes, slashes, dots or whitespace ("1234 - 5678 - 9012"). Seven or more
# digits in all: shorter numbers are counts, codes and durations.
NUMERIC_ID_RE = re.compile(r"\b\d+(?:(?:\s*[-/.]\s*|\s+)\d+)*\b")
NUMERIC_ID_MIN_DIGITS = 7


def short_hash(value: Any, *, length: int = 12) -> str:
    raw = str(value).encode("utf-8", errors="ignore")
    return hashlib.sha256(raw).hexdigest()[:length]


def _empty_hash_key() -> bytes:
    return b""


_hash_key_source: Callable[[], bytes] = _empty_hash_key


def set_hash_key_source(source: Callable[[], bytes] | None) -> None:
    """Install the callable that returns the ``private_hash`` key; None restores b"".

    The library reads no environment variables, so the host supplies the key. The
    callable runs on every ``private_hash`` call, so a changed key applies at once. The
    application installs a reader of ``TELEMETRY_HASH_SALT`` in ``core/telemetry.py``.
    """
    global _hash_key_source
    _hash_key_source = source if source is not None else _empty_hash_key


def private_hash(value: Any, *, length: int = 16) -> str:
    """Keyed hash of a sensitive business identifier for telemetry correlation.

    HMAC-SHA256 keyed with the host's key (see ``set_hash_key_source``; in the
    application, ``TELEMETRY_HASH_SALT``) so that identical values correlate only
    under the same deployment secret. Production startup requires the secret
    (``core.platform.production``); locally an empty key still produces a stable
    value. Outputs are stored only inside event and audit metadata and are never
    used as lookup keys.
    """
    key = _hash_key_source()
    raw = str(value).encode("utf-8", errors="ignore")
    return hmac.new(key, raw, hashlib.sha256).hexdigest()[:length]


def _mask_text(text: str, *, keep_tail: int = 4) -> str:
    if not text:
        return text
    if len(text) <= keep_tail:
        return "*" * len(text)
    return f"***{text[-keep_tail:]}"


def _mask_numeric_id(match: re.Match[str]) -> str:
    number = match.group(0)
    if sum(character.isdigit() for character in number) >= NUMERIC_ID_MIN_DIGITS:
        return "[ID]"
    return number


def _redact_free_text(text: str) -> str:
    redacted = API_KEY_RE.sub("[API_KEY]", text)
    redacted = EMAIL_RE.sub("[EMAIL]", redacted)
    redacted = PHONE_RE.sub("[PHONE]", redacted)
    redacted = VIN_RE.sub("[VIN]", redacted)
    redacted = POLICY_LIKE_RE.sub("[ID]", redacted)
    redacted = NUMERIC_ID_RE.sub(_mask_numeric_id, redacted)
    return redacted[:1000]


def error_summary(exc: BaseException) -> str:
    """Bounded, content-free description of a failure.

    Exception text can echo request details, document values or SQL
    parameters; keep only the class plus a numeric status/code when one is
    exposed.
    """
    summary = type(exc).__name__
    code = getattr(exc, "code", None)
    if code is None:
        code = getattr(exc, "status_code", None)
    if isinstance(code, bool):
        code = None
    if isinstance(code, int) or (isinstance(code, str) and code.isdigit()):
        summary = f"{summary} {code}"
    return summary[:120]


def redact_value(value: Any, key: str | None = None) -> Any:
    if value is None or isinstance(value, (bool, int, float)):
        return value

    if isinstance(value, dict):
        return redact_payload(value)
    if isinstance(value, list):
        return [redact_value(v, key=key) for v in value]
    if isinstance(value, tuple):
        return [redact_value(v, key=key) for v in value]

    text = str(value)
    k = (key or "").lower().strip()

    if k in {"message", "error", "error_message", "detail"}:
        return _redact_free_text(text)
    if k in {"file_hash", "hash", "layout_fingerprint"}:
        return text
    if k in {"policy_number", "policy_no"}:
        return f"policy#{private_hash(text)}"
    if k == "vin":
        return f"vin#{private_hash(text)}"
    if k in {"insured_name", "business_name", "holder_name"}:
        return f"name#{private_hash(text)}"
    if k in {"address", "insured_address"}:
        return f"addr#{private_hash(text)}"

    if k in SENSITIVE_KEYS or any(s in k for s in ("password", "secret", "token", "api_key")):
        return "[REDACTED]"

    if not text:
        return text

    if EMAIL_RE.search(text) or PHONE_RE.search(text):
        return "[REDACTED]"

    if API_KEY_RE.fullmatch(text) and len(text) >= 24:
        return "[REDACTED]"

    if VIN_RE.search(text):
        return VIN_RE.sub("[VIN]", text)

    # Mask obvious long identifier-like strings even if the key is not known.
    if (
        len(text) >= 12
        and re.fullmatch(r"[A-Za-z0-9\-_/ ]+", text)
        and sum(ch.isdigit() for ch in text) >= 4
    ):
        return _mask_text(text, keep_tail=4)

    return text


def redact_payload(payload: Any) -> Any:
    if isinstance(payload, dict):
        return {k: redact_value(v, key=k) for k, v in payload.items()}
    if isinstance(payload, list):
        return [redact_value(v) for v in payload]
    if isinstance(payload, tuple):
        return [redact_value(v) for v in payload]
    return redact_value(payload)
