"""Provider-independent identity for the extraction behavior contract."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Mapping
from pathlib import Path

# The model each extraction provider uses for routing and extraction. The
# model name is part of the fingerprint, so results and caches never mix.
PROVIDER_MODELS = {
    "gemini": "gemini-3.1-flash-lite",
    "openai": "gpt-6-luna",
}
PROVIDER_API_KEYS = {"gemini": "GEMINI_API_KEY", "openai": "OPENAI_API_KEY"}
PROVIDER_LABELS = {"gemini": "Gemini", "openai": "OpenAI"}


def extraction_provider(env: Mapping[str, str] | None = None) -> str:
    """The provider named by ``EXTRACTION_PROVIDER``; Gemini when unset."""
    source = os.environ if env is None else env
    value = (source.get("EXTRACTION_PROVIDER") or "gemini").strip().lower()
    if value not in PROVIDER_MODELS:
        raise ValueError(
            f"EXTRACTION_PROVIDER must be one of {', '.join(sorted(PROVIDER_MODELS))}."
        )
    return value


# Read once per process: every role must see the same contract identity.
EXTRACTION_PROVIDER = extraction_provider()
ROUTING_MODEL = PROVIDER_MODELS[EXTRACTION_PROVIDER]
EXTRACTION_MODEL = PROVIDER_MODELS[EXTRACTION_PROVIDER]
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
