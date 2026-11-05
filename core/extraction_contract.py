"""Provider-independent identity for the extraction behavior contract."""

from __future__ import annotations

import hashlib
from pathlib import Path

ROUTING_MODEL = "gemini-3.1-flash-lite"
EXTRACTION_MODEL = "gemini-3.1-flash-lite"
EXTRACTION_CONTRACT_VERSION = "2026.09.30.1"
THINKING_LEVEL = "minimal"

_REPO_ROOT = Path(__file__).resolve().parents[1]
_CARRIER_HINTS_PATH = _REPO_ROOT / "data" / "carrier_hints.json"


def static_carrier_hints_digest() -> str:
    try:
        content = _CARRIER_HINTS_PATH.read_bytes()
    except OSError:
        content = b""
    return hashlib.sha256(content).hexdigest()[:12]


def extraction_contract_fingerprint() -> str:
    payload = "|".join(
        (
            EXTRACTION_CONTRACT_VERSION,
            ROUTING_MODEL,
            EXTRACTION_MODEL,
            THINKING_LEVEL,
            static_carrier_hints_digest(),
        )
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
