"""Compatibility re-export; the implementation lives in `policyextract.pipeline.strategy`.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.pipeline.strategy import (
    DEFAULT_STRATEGY_REASON_CODE,
    PDF_MAGIC,
    STRATEGY_METADATA_KEYS,
    DocumentKindHint,
    ExtractionStrategy,
    PreflightSignals,
    StrategyDecision,
    bounded_strategy_metadata,
    collect_preflight_signals,
    enforce_one_shot_only,
    select_extraction_strategy,
    strategy_event_metadata,
    strategy_quality_flags,
)

__all__ = [
    "DEFAULT_STRATEGY_REASON_CODE",
    "PDF_MAGIC",
    "STRATEGY_METADATA_KEYS",
    "DocumentKindHint",
    "ExtractionStrategy",
    "PreflightSignals",
    "StrategyDecision",
    "bounded_strategy_metadata",
    "collect_preflight_signals",
    "enforce_one_shot_only",
    "select_extraction_strategy",
    "strategy_event_metadata",
    "strategy_quality_flags",
]
