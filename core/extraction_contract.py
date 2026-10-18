"""Provider-independent identity and model selection for extraction."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

EXTRACTION_CONTRACT_VERSION = "2026.10.07.1"
_REPO_ROOT = Path(__file__).resolve().parents[1]
_CARRIER_HINTS_PATH = _REPO_ROOT / "data" / "carrier_hints.json"


@dataclass(frozen=True, slots=True)
class ExtractionModelConfig:
    """The same selection is used by routing, extraction and verification."""

    provider: str = "openai"
    extraction_model: str = "gpt-6-luna"
    routing_model: str = "gpt-6-luna"
    thinking_level: str = "none"
    pdf_detail: str = "auto"
    gemini_cache_mode: str = "off"

    def __post_init__(self) -> None:
        if self.provider not in {"openai", "gemini"}:
            raise ValueError("EXTRACTION_PROVIDER must be openai or gemini")
        prefix = "gpt-" if self.provider == "openai" else "gemini-"
        if not all(
            m.startswith(prefix) and len(m) <= 128
            for m in (self.extraction_model, self.routing_model)
        ):
            raise ValueError("Extraction models must match the selected provider")
        efforts = (
            {"none", "low", "medium", "high", "xhigh", "max"}
            if self.provider == "openai"
            else {"minimal", "low", "medium", "high"}
        )
        if self.thinking_level not in efforts:
            raise ValueError("Invalid extraction reasoning effort for the selected provider")
        if self.pdf_detail not in {"auto", "low", "high"}:
            raise ValueError("EXTRACTION_PDF_DETAIL must be auto, low or high")

        if self.gemini_cache_mode not in {"off", "implicit", "prefix", "explicit"}:
            raise ValueError(
                "EXTRACTION_GEMINI_CACHE_MODE must be off, implicit, prefix or explicit"
            )

    @property
    def api_key_env_var(self) -> str:
        return "OPENAI_API_KEY" if self.provider == "openai" else "GEMINI_API_KEY"

    def fingerprint(self) -> str:
        payload = "|".join(
            (
                EXTRACTION_CONTRACT_VERSION,
                self.provider,
                self.routing_model,
                self.extraction_model,
                self.thinking_level,
                self.pdf_detail,
                static_carrier_hints_digest(),
            )
        )
        if self.provider == "gemini":
            payload += "|gemini_cache=" + self.gemini_cache_mode
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def get_extraction_config(env: Mapping[str, str] | None = None) -> ExtractionModelConfig:
    source = os.environ if env is None else env
    provider = (source.get("EXTRACTION_PROVIDER") or "openai").strip().lower()
    default_model = "gpt-6-luna" if provider == "openai" else "gemini-3.1-flash-lite"
    model = (source.get("EXTRACTION_MODEL") or default_model).strip()
    return ExtractionModelConfig(
        provider=provider,
        extraction_model=model,
        routing_model=(source.get("EXTRACTION_ROUTING_MODEL") or model).strip(),
        thinking_level=(
            source.get("EXTRACTION_REASONING_EFFORT")
            or ("none" if provider == "openai" else "minimal")
        )
        .strip()
        .lower(),
        pdf_detail=(source.get("EXTRACTION_PDF_DETAIL") or "auto").strip().lower(),
        gemini_cache_mode=(source.get("EXTRACTION_GEMINI_CACHE_MODE") or "off").strip().lower(),
    )


def static_carrier_hints_digest() -> str:
    try:
        content = _CARRIER_HINTS_PATH.read_bytes()
    except OSError:
        content = b""
    return hashlib.sha256(content).hexdigest()[:12]


def extraction_contract_fingerprint(config: ExtractionModelConfig | None = None) -> str:
    return (config or get_extraction_config()).fingerprint()


_DEFAULT_CONFIG = get_extraction_config()
ROUTING_MODEL = _DEFAULT_CONFIG.routing_model
EXTRACTION_MODEL = _DEFAULT_CONFIG.extraction_model
THINKING_LEVEL = _DEFAULT_CONFIG.thinking_level
