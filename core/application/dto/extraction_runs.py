"""Detached extraction-run read models for Process Policies history."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class ExtractionRunSummary:
    id: int
    status: str
    correlation_id: str
    document_sha256_short: str
    started_at: datetime | None
    completed_at: datetime | None
    duration_ms: int | None
    document_type: str | None
    resolved_policy_type: str | None
    extraction_model: str | None
    contract_version: str | None
    policy_id: int | None
    document_id: int | None
    total_tokens: int | None
    cost: float | None
    error_class: str | None


@dataclass(frozen=True)
class ExtractionRunDetail:
    id: int
    status: str
    correlation_id: str
    document_sha256: str
    document_sha256_short: str
    started_at: datetime | None
    completed_at: datetime | None
    duration_ms: int | None
    requested_policy_type: str | None
    resolved_policy_type: str | None
    document_type: str | None
    extraction_goal: str | None
    routing_source: str | None
    source: str | None
    contract_version: str | None
    routing_model: str | None
    extraction_model: str | None
    config_fingerprint: str | None
    input_tokens: int | None
    cached_input_tokens: int | None
    output_tokens: int | None
    total_tokens: int | None
    cost: float | None
    retry_count: int
    error_class: str | None
    policy_id: int | None
    document_id: int | None
    step_count: int
    quality_flag_count: int
