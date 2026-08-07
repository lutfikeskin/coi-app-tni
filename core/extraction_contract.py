"""Provider-independent identity for the extraction behavior contract."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path


DEFAULT_ROUTING_MODEL = "gemini-3.1-flash-lite"
DEFAULT_EXTRACTION_MODEL = "gemini-3.1-flash-lite"
DEFAULT_THINKING_BUDGET = 0
EXTRACTION_CONTRACT_VERSION = "2026.07.09.1"


def _resolve_model_name(raw: str | None, default: str) -> str:
    if raw is None:
        return default
    value = raw.strip()
    return value if value else default


def _resolve_thinking_budget(raw: str | None) -> int:
    if raw is None:
        return DEFAULT_THINKING_BUDGET
    value = raw.strip()
    if not value:
        return DEFAULT_THINKING_BUDGET
    try:
        return int(value)
    except ValueError:
        return DEFAULT_THINKING_BUDGET


ROUTING_MODEL = _resolve_model_name(os.environ.get("COI_ROUTING_MODEL"), DEFAULT_ROUTING_MODEL)
EXTRACTION_MODEL = _resolve_model_name(
    os.environ.get("COI_EXTRACTION_MODEL"), DEFAULT_EXTRACTION_MODEL
)
THINKING_BUDGET = _resolve_thinking_budget(os.environ.get("COI_THINKING_BUDGET"))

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
            str(THINKING_BUDGET),
            static_carrier_hints_digest(),
        )
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
