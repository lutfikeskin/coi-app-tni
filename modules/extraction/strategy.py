"""Provider-free extraction strategy contract.

M12 introduces explicit ``ONE_SHOT`` / ``TARGETED`` types. This module selects
``ONE_SHOT`` for every current route and does not issue a provider call.
``TARGETED`` remains a reserved type until a later evidence-gated mapping pass
is authorized.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Mapping, Optional

PDF_MAGIC = b"%PDF"
DEFAULT_STRATEGY_REASON_CODE = "DEFAULT_ONE_SHOT"
STRATEGY_METADATA_KEYS = (
    "extraction_strategy",
    "strategy_reason_code",
    "file_valid",
    "file_size_bytes",
    "page_count",
    "native_text_available",
    "native_text_char_count",
    "document_kind_hint",
    "mapping_pass_enabled",
    "mapping_pass_call_count",
)
_EVENT_STRATEGY_KEYS = (
    "extraction_strategy",
    "strategy_reason_code",
    "mapping_pass_enabled",
    "mapping_pass_call_count",
)


class ExtractionStrategy(str, Enum):
    ONE_SHOT = "ONE_SHOT"
    TARGETED = "TARGETED"


class DocumentKindHint(str, Enum):
    NATIVE = "native"
    SCANNED = "scanned"
    MIXED = "mixed"
    UNKNOWN = "unknown"


_ALLOWED_STRATEGY_REASON_CODES = frozenset((DEFAULT_STRATEGY_REASON_CODE,))
_ALLOWED_DOCUMENT_KIND_HINTS = frozenset(
    (
        DocumentKindHint.NATIVE.value,
        DocumentKindHint.SCANNED.value,
        DocumentKindHint.MIXED.value,
        DocumentKindHint.UNKNOWN.value,
    )
)


@dataclass(frozen=True)
class PreflightSignals:
    """Minimal deterministic PDF signals already available without new infrastructure."""

    file_valid: bool
    file_size_bytes: int
    page_count: int
    native_text_available: bool
    native_text_char_count: int
    document_kind_hint: str


@dataclass(frozen=True)
class StrategyDecision:
    strategy: ExtractionStrategy
    reason_code: str
    signals: PreflightSignals
    mapping_pass_enabled: bool = False
    mapping_pass_call_count: int = 0


def _safe_page_count(processor: Any) -> int:
    try:
        page_count = int(processor.get_page_count())
    except Exception:
        return 0
    if page_count < 0:
        return 0
    return page_count


def _safe_page_text(processor: Any, page_index: int) -> str:
    extract = getattr(processor, "extract_text", None)
    if not callable(extract):
        return ""
    try:
        text = extract([page_index])
    except Exception:
        return ""
    if not isinstance(text, str):
        return ""
    return text


def _sample_page_indices(page_count: int) -> tuple[int, ...]:
    if page_count <= 0:
        return ()
    if page_count == 1:
        return (0,)
    if page_count == 2:
        return (0, 1)
    return (0, page_count // 2, page_count - 1)


def collect_preflight_signals(processor: Any, file_bytes: bytes) -> PreflightSignals:
    """Expose only existing light-preflight signals. Never stores page text."""

    payload = file_bytes if isinstance(file_bytes, (bytes, bytearray)) else b""
    file_size_bytes = len(payload)
    magic_ok = bytes(payload[:4]) == PDF_MAGIC
    page_count = _safe_page_count(processor)
    file_valid = magic_ok and page_count >= 1
    if page_count < 1:
        return PreflightSignals(
            file_valid=file_valid,
            file_size_bytes=file_size_bytes,
            page_count=page_count,
            native_text_available=False,
            native_text_char_count=0,
            document_kind_hint=DocumentKindHint.UNKNOWN.value,
        )

    sampled = 0
    pages_with_text = 0
    native_text_char_count = 0
    for page_index in _sample_page_indices(page_count):
        sampled += 1
        text = _safe_page_text(processor, page_index).strip()
        if text:
            pages_with_text += 1
            native_text_char_count += len(text)

    if sampled == 0:
        hint = DocumentKindHint.UNKNOWN
    elif pages_with_text == 0:
        hint = DocumentKindHint.SCANNED
    elif pages_with_text == sampled:
        hint = DocumentKindHint.NATIVE
    else:
        hint = DocumentKindHint.MIXED

    return PreflightSignals(
        file_valid=file_valid,
        file_size_bytes=file_size_bytes,
        page_count=page_count,
        native_text_available=pages_with_text > 0,
        native_text_char_count=native_text_char_count,
        document_kind_hint=hint.value,
    )


def select_extraction_strategy(
    signals: PreflightSignals,
    *,
    user_selected_product: Optional[str] = None,
    resolved_product: Optional[str] = None,
    document_type: Optional[str] = None,
    model_confidence: Optional[str] = None,
) -> StrategyDecision:
    """Deterministic system authority. Always ``ONE_SHOT`` for this milestone.

    Product, document type, and model confidence are accepted so callers cannot
    accidentally invent a second selector, but they do not change the result.
    ``TARGETED`` is not enabled and no mapping pass is authorized.
    """

    del user_selected_product, resolved_product, document_type, model_confidence
    return StrategyDecision(
        strategy=ExtractionStrategy.ONE_SHOT,
        reason_code=DEFAULT_STRATEGY_REASON_CODE,
        signals=signals,
        mapping_pass_enabled=False,
        mapping_pass_call_count=0,
    )


def enforce_one_shot_only(decision: StrategyDecision) -> StrategyDecision:
    """Reject any strategy decision that would activate deferred M12 behavior."""

    if decision.strategy is not ExtractionStrategy.ONE_SHOT:
        raise ValueError(
            "TARGETED extraction is deferred; only ONE_SHOT is enabled"
        )
    if decision.mapping_pass_enabled or decision.mapping_pass_call_count != 0:
        raise ValueError("mapping pass is deferred and must not be enabled or called")
    return decision


def bounded_strategy_metadata(decision: StrategyDecision) -> dict[str, Any]:
    """Serialize only the fail-closed, privacy-safe strategy contract."""

    enforce_one_shot_only(decision)
    if (
        not isinstance(decision.reason_code, str)
        or decision.reason_code not in _ALLOWED_STRATEGY_REASON_CODES
    ):
        raise ValueError("strategy reason code is not allowlisted")
    signals = decision.signals
    if (
        not isinstance(signals.document_kind_hint, str)
        or signals.document_kind_hint not in _ALLOWED_DOCUMENT_KIND_HINTS
    ):
        raise ValueError("document kind hint is not allowlisted")
    return {
        "extraction_strategy": decision.strategy.value,
        "strategy_reason_code": decision.reason_code,
        "file_valid": bool(signals.file_valid),
        "file_size_bytes": int(signals.file_size_bytes),
        "page_count": int(signals.page_count),
        "native_text_available": bool(signals.native_text_available),
        "native_text_char_count": int(signals.native_text_char_count),
        "document_kind_hint": str(signals.document_kind_hint),
        "mapping_pass_enabled": bool(decision.mapping_pass_enabled),
        "mapping_pass_call_count": int(decision.mapping_pass_call_count),
    }


def strategy_event_metadata(usage_metadata: Mapping[str, Any] | None) -> dict[str, Any]:
    usage = usage_metadata or {}
    return {
        key: usage[key]
        for key in _EVENT_STRATEGY_KEYS
        if key in usage
    }


def strategy_quality_flags(usage_metadata: Mapping[str, Any] | None) -> dict[str, Any]:
    usage = usage_metadata or {}
    return {
        key: usage[key]
        for key in STRATEGY_METADATA_KEYS
        if key in usage
    }
