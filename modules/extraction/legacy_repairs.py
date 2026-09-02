"""Route-gated compatibility repairs for legacy extraction behavior.

This module is intentionally an explicit orchestration stage rather than a
repair registry.  The primary provider result remains authoritative unless a
listed, bounded compatibility rule is allowed for the effective route.
"""

from __future__ import annotations

from typing import Any

from .coverage_text_candidates import (
    apply_coverage_text_candidates,
    extract_coverage_text_candidates,
)
from .gl_flat_limits import apply_gl_flat_repairs
from .memo_cargo_reefer import apply_memo_cargo_reefer_repairs
from .memo_physical_damage import apply_memo_physical_damage_repairs


_AUTO_POLICY_TYPES = frozenset({"commercial_auto", "personal_auto"})
_GL_POLICY_TYPES = frozenset(
    {"commercial_auto", "general_liability", "bop", "commercial_package"}
)
_MEMO_REPAIR_ROUTE = (
    "commercial_auto",
    "memorandum",
    "coi_summary",
)


def _coi_policy_rows(final: dict[str, Any]) -> list[dict[str, Any]]:
    summary = final.get("coi_summary")
    if not isinstance(summary, dict):
        return []
    policies = summary.get("policies")
    if not isinstance(policies, list):
        return []
    return [row for row in policies if isinstance(row, dict)]


def resolve_coi_summary_target_rows(final: dict[str, Any]) -> list[dict[str, Any]]:
    """Resolve a COI repair to one policy number or one sole policy row.

    An empty result is deliberately fail-closed for an absent, unmatched, or
    ambiguous summary.  Callers must not fan one document-level repair out to
    multiple policies.
    """
    policies = _coi_policy_rows(final)
    if not policies:
        return []

    policy = final.get("policy")
    policy_number = str((policy or {}).get("policy_number") or "").strip().lower()
    if policy_number:
        matched = [
            row
            for row in policies
            if str(row.get("policy_number") or "").strip().lower() == policy_number
        ]
        if len(matched) == 1:
            return matched
        if matched:
            return []
    if len(policies) == 1:
        return [policies[0]]
    return []


def _coi_target_status(final: dict[str, Any]) -> tuple[list[dict[str, Any]], str | None]:
    """Return target rows and a bounded reason when COI attribution fails."""
    policies = _coi_policy_rows(final)
    targets = resolve_coi_summary_target_rows(final)
    if targets:
        return targets, None
    if len(policies) > 1:
        return [], "ambiguous_policy_rows"
    return [], "missing_policy_target"


def _record_coi_skip(final: dict[str, Any], audit_key: str, reason: str) -> None:
    policy_count = len(_coi_policy_rows(final))
    final.setdefault("extraction_audit", {}).setdefault(audit_key, []).append(
        {
            "field": "coi_summary_policy_limits",
            "status": "skipped",
            "reason": reason,
            "policy_row_count": policy_count,
        }
    )


def apply_legacy_repairs(
    final: dict[str, Any],
    processor,
    *,
    policy_type: str,
    document_type: str,
    policy_data_source: str,
) -> None:
    """Apply only the frozen compatibility repairs for one effective route.

    Route inputs are passed by the assembly boundary.  No carrier name,
    provider confidence, or inferred repair authority is consulted here.
    """
    # General local-text candidates are retained only for the proven full
    # policy auto routes.  COI and memorandum payloads use their own bounded
    # policy-row repair rules below.
    if policy_data_source == "full_policy" and policy_type in _AUTO_POLICY_TYPES:
        candidates = extract_coverage_text_candidates(
            processor,
            policy_type,
            final.get("vehicles") or [],
        )
        apply_coverage_text_candidates(final, candidates, policy_type)

    # GL recovery remains available for the supported commercial products on
    # extractable policy/COI routes.  It keeps its existing fill-only and
    # unique-policy/sole-row attribution behavior.
    if (
        policy_data_source in {"full_policy", "coi_summary"}
        and policy_type in _GL_POLICY_TYPES
        and document_type not in {"quote", "endorsement"}
    ):
        apply_gl_flat_repairs(
            final,
            processor,
            policy_type,
            policy_data_source=policy_data_source,
        )

    # Memo-only repairs are intentionally narrower than GL recovery.  The
    # effective route must be exactly commercial_auto + memorandum + COI.
    if (policy_type, document_type, policy_data_source) != _MEMO_REPAIR_ROUTE:
        return

    target_rows, reason = _coi_target_status(final)
    if not target_rows:
        _record_coi_skip(final, "memo_cargo_reefer", reason or "missing_policy_target")
        _record_coi_skip(final, "memo_physical_damage", reason or "missing_policy_target")
        return

    apply_memo_cargo_reefer_repairs(
        final,
        processor,
        policy_type=policy_type,
        document_type=document_type,
        policy_data_source=policy_data_source,
        target_rows=target_rows,
    )
    apply_memo_physical_damage_repairs(
        final,
        processor,
        policy_type=policy_type,
        document_type=document_type,
        policy_data_source=policy_data_source,
        target_rows=target_rows,
    )


__all__ = ["apply_legacy_repairs", "resolve_coi_summary_target_rows"]
