"""Fixtures shared with the Milestone 1 replay oracle.

The product isolation tests replay the frozen cases, so they use the oracle's own
``replay_env`` (repository root as working directory, a private result cache and
no network) instead of a copy.
"""

from tests.library.test_pipeline_replay import replay_env  # noqa: F401
