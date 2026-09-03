"""Extraction evaluation control plane."""

from .cli import main, _default_max_cases
from .contract import (
    COHORT_AUTHORITY,
    DEFAULT_BASELINE_REPORT,
    METRICS_CONTRACT,
    M07_DIAGNOSTIC_PROTOCOL_VERSION,
    M07_DIAGNOSTIC_STAGES,
    REPORT_SCHEMA_VERSION,
    _cache_identity_changed,
    _contract_identity,
    _report_identity,
    _semantic_contract_changed,
)
from .live_runner import _durable_run_usage, _live_cases, _run_live_cases
from .m07_gate import (
    _cohort_m07_stage_aggregates,
    _m07_stage_aggregates,
    _run_m07_gate,
    _safe_m07_stage_aggregates,
    _safe_repeat_metrics,
)
from .privacy import (
    _public_live_metrics,
    _public_m07_gate,
    _public_readiness,
    _tracked_baseline_payload,
)
from .report import (
    _baseline_comparison,
    _cohort_metrics,
    _metric_deltas,
    _nearest_rank_percentile,
    _persist_report,
    _quality_gate,
    _render_markdown,
    _summarize_cases,
    _summarize_checks,
)
