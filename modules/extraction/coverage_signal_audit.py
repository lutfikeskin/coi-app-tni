"""Compatibility re-export; the implementation lives in `policyextract.pipeline.coverage_signal_audit`.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.pipeline.coverage_signal_audit import (
    audit_coverage_signal_gaps,
    collect_coverage_text_signals,
)

__all__ = [
    "audit_coverage_signal_gaps",
    "collect_coverage_text_signals",
]
