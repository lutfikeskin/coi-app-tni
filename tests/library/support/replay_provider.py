"""Compatibility re-export; the implementation lives in `policyextract.testing`.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.testing.replay_provider import (
    REPLAY_DOCUMENT_TOKEN,
    REPLAY_LATENCY_MS,
    REPLAY_TOKEN_USAGE,
    ReplayProvider,
)

__all__ = [
    "REPLAY_DOCUMENT_TOKEN",
    "REPLAY_LATENCY_MS",
    "REPLAY_TOKEN_USAGE",
    "ReplayProvider",
]
