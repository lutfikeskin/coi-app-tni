"""Policy-type helpers shared by extraction routing and post-processing.

App-side until the pipeline moves into the library (Milestone 3b of the
extraction library ExecPlan).
"""

_UNSET_POLICY_TYPE_TOKENS = frozenset({"", "unknown"})


def is_unset_policy_type(value: str | None) -> bool:
    return str(value or "").strip().lower() in _UNSET_POLICY_TYPE_TOKENS
