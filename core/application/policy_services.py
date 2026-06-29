"""Backward-compatible re-exports for split policy application services."""

from core.application.policy_persistence import PolicyPersistenceService
from core.application.policy_query import PolicyQueryService

__all__ = ["PolicyPersistenceService", "PolicyQueryService"]
