from __future__ import annotations

import json
import re
from collections.abc import Iterator
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
from sqlalchemy import func, or_
from sqlalchemy.orm import Session, selectinload

from core.logger import logger
from core.telemetry import TelemetryService, private_hash
from core.audit import AuditActor, AuditService
from utils.naic_utils import normalize_policy_naic_fields
from utils.vehicle_utils import refine_vehicle_type
from utils.vehicle_display import normalize_vehicle_record
from core.coverage_normalization import coerce_limit_int
from core.coverage_persistence import (
    append_coverage_from_dict,
    clone_coverage_row,
    norm_vin,
)
from core.policy_limits import derive_coverage_flags
from core.coi_payload import COIService

from .customer_resolver import CustomerResolver
from .database import (
    Policy,
    Vehicle,
    Driver,
    Coverage,
    ApiUsage,
    PolicyRelationship,
    PolicyEndorsement,
    Customer,
    CustomerEntity,
)
from .duplicate_detection import DuplicateDetectionService

EASTERN = ZoneInfo("America/New_York")


def _today_start_utc_naive() -> datetime:
    """Returns the UTC equivalent (naive) of midnight today in US Eastern time.

    Stored ApiUsage timestamps are UTC-naive (datetime.utcnow), so we strip tzinfo
    after converting back to UTC for direct comparison.
    """
    now_et = datetime.now(EASTERN)
    midnight_et = now_et.replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight_et.astimezone(ZoneInfo("UTC")).replace(tzinfo=None)

ACCOUNT_TYPE_BY_POLICY = {
    "personal_auto": "Personal",
    "commercial_auto": "Commercial",
    "general_liability": "Commercial",
    "bop": "Commercial",
    "commercial_package": "Commercial",
    "umbrella": "Commercial",
    "motor_truck_cargo": "Commercial",
    "unknown": "Commercial" # Default to Commercial for unknown if we somehow get here
}


FLAT_LIMIT_POLICY_KEYS = (
    "liability_limit",
    "general_liability_limit",
    "cargo_limit",
    "cargo_deductible",
    "um_uim_limit",
    "med_pay_limit",
    "pip_limit",
    "comp_deductible",
    "coll_deductible",
)

COVERAGE_FLAG_POLICY_KEYS = (
    "has_auto_liability",
    "has_general_liability",
    "has_full_collision",
)


def reconcile_flat_limits_into_coverages(extraction_result: dict) -> None:
    """Merge editable flat limit fields into coverages[]; strip non-authoritative flags."""
    from modules.extraction.coverage_backfill import apply_flat_limit_edits

    policy = extraction_result.setdefault("policy", {})
    classification = extraction_result.get("classification") or {}
    flat = {key: policy.get(key) for key in FLAT_LIMIT_POLICY_KEYS}
    policy_type = policy.get("policy_type") or classification.get("policy_type")
    flat["policy_type"] = policy_type
    extraction_result["coverages"] = apply_flat_limit_edits(
        extraction_result.get("coverages") or [],
        flat,
        policy_type,
    )
    for key in COVERAGE_FLAG_POLICY_KEYS:
        policy.pop(key, None)


def build_extraction_extras_json(extraction_result: dict) -> str | None:
    """
    JSON blob for compliance, statutory/UM policy annotations, and per-row vehicle/coverage
    fields that are not stored in relational columns.
    """
    comp = dict(extraction_result.get("compliance") or {})
    policy_data_source = extraction_result.get("policy_data_source")
    pol = extraction_result.get("policy") or {}
    coverages = extraction_result.get("coverages") or []
    vehicles = extraction_result.get("vehicles") or []
    audits = extraction_result.get("audits") or {}
    # Slim view of extraction_audit — only fields we want persisted (the
    # full dict has rejected_coverages, errors, classification_warnings, etc.
    # which can be noisy; we save the items most useful for downstream review).
    raw_audit = extraction_result.get("extraction_audit") or {}
    extraction_audit = {
        k: raw_audit[k]
        for k in ("backfilled_coverages", "rejected_coverages", "liability_normalization")
        if raw_audit.get(k)
    }
    pol_ont = {k: pol.get(k) for k in (
        "um_stacked_effective_limit",
        "statutory_auto_liability_display",
        "statutory_auto_liability_resolved",
    ) if pol.get(k) is not None}
    veh_ont = [
        {
            "vin": v.get("vin"),
            "covered_auto_symbols": v.get("covered_auto_symbols"),
            "radius_of_operation": v.get("radius_of_operation"),
            "business_use_class": v.get("business_use_class"),
        }
        for v in vehicles
    ]
    cov_ont = [
        {
            "coverage_code": c.get("coverage_code"),
            "vehicle_vin": c.get("vehicle_vin"),
            "hnoa_basis": c.get("hnoa_basis"),
            "hnoa_attached_to": c.get("hnoa_attached_to"),
            "limit_descriptor": c.get("limit_descriptor"),
        }
        for c in coverages
    ]

    def _row_has_values(d: dict) -> bool:
        return any(v not in (None, "", [], {}) for v in d.values())

    has_content = (
        bool(comp)
        or bool(pol_ont)
        or bool(policy_data_source)
        or bool(audits)
        or bool(extraction_audit)
        or any(_row_has_values(d) for d in veh_ont)
        or any(_row_has_values(d) for d in cov_ont)
    )
    if not has_content:
        return None
    payload = {
        "policy_data_source": policy_data_source,
        "compliance": comp,
        "audits": audits,
        "extraction_audit": extraction_audit,
        "policy_ontology": pol_ont,
        "vehicles_ontology": veh_ont,
        "coverages_ontology": cov_ont,
    }
    return json.dumps(payload, sort_keys=True, default=str)

SQL_SCHEMA_CONTEXT = """
You are a SQLite expert. Convert the user question into a valid SQL query.

Database Schema:
Table 'policies':
  - id (int)
  - carrier_name (text)
  - policy_number (text)
  - effective_date (date YYYY-MM-DD)
  - expiration_date (date YYYY-MM-DD)
  - liability_limit (text, e.g. '$1,000,000')
  - general_liability_limit (text, e.g. '$1,000,000 Occ')
  - insured_name (text)
  - premium (text)
  - has_full_collision (bool)
  - policy_type (text, e.g. 'personal_auto', 'commercial_auto', 'general_liability')
  - account_type (text, e.g. 'Personal', 'Commercial')
  - has_auto_liability (bool)
  - has_general_liability (bool)

Table 'vehicles':
  - policy_id (fk to policies.id)
  - year (int)
  - make (text)
  - model (text)
  - vin (text)
  - gvw (int)
  - vehicle_type (text, e.g. 'Straight Truck', 'Tractor', 'Cargo Van')
  - chassis (text, e.g. 'Cab Chassis', 'Pickup')
  - body (text, e.g. 'Box', 'Dump')

Table 'drivers':
  - policy_id (fk to policies.id)
  - full_name (text)
  - license_number (text)
  - is_excluded (bool)

Table 'coverages':
  - policy_id (fk to policies.id)
  - coverage_code (text, e.g. 'AUTO_LIAB_BI', 'GL_OCCURRENCE')
  - family (text, e.g. 'auto_liability', 'general_liability')
  - per_person (int)
  - per_accident (int)
  - per_occurrence (int)
  - combined_single_limit (int)
  - aggregate (int)
  - deductible (int)
  - type (text, display name)

Rules:
1. Return ONLY the raw SQL query. No markdown, no explanations.
2. DO NOT include semicolons (;) at the end of the query.
3. Use LIKE for text searching (case insensitive).
4. Handle currency strings in 'liability_limit' or 'premium' by stripping '$' and ',' if mathematical comparison is needed (e.g. CAST(REPLACE(REPLACE(premium, '$', ''), ',', '') AS FLOAT)).
5. If asking for specific coverages like "Comp/Coll", check 'has_full_collision' or join with coverages table if needed (but currently simplified to boolean flags on policy).
""".strip()

class PolicyService:
    """Compatibility facade for the split policy application services.

    Existing Streamlit callers can keep importing this class while query and
    persistence behavior lives in core.application.policy_services.
    """

    from core.application.policy_services import PolicyPersistenceService as _PolicyPersistenceService

    CRITICAL_CONFIDENCE_FIELDS = _PolicyPersistenceService.CRITICAL_CONFIDENCE_FIELDS
    REQUIRED_FOR_COI = _PolicyPersistenceService.REQUIRED_FOR_COI
    RECOMMENDED_FOR_COI = _PolicyPersistenceService.RECOMMENDED_FOR_COI
    RELATIONSHIP_SCORE_THRESHOLD = _PolicyPersistenceService.RELATIONSHIP_SCORE_THRESHOLD
    RELATIONSHIP_CANDIDATE_LIMIT = _PolicyPersistenceService.RELATIONSHIP_CANDIDATE_LIMIT

    def __init__(self, session: Session, actor: AuditActor | None = None):
        from core.application.policy_services import PolicyPersistenceService, PolicyQueryService

        self.session = session
        self.actor = actor
        self._query = PolicyQueryService(session, actor=actor)
        self._persistence = PolicyPersistenceService(session, actor=actor)

    def __getattr__(self, name):
        if hasattr(self._persistence, name):
            return getattr(self._persistence, name)
        return getattr(self._query, name)

    @classmethod
    def compute_completeness_score(cls, policy_data, document_type):
        from core.application.policy_services import PolicyPersistenceService

        return PolicyPersistenceService.compute_completeness_score(policy_data, document_type)

class UsageService:
    PRICING = {
        # Gemini 3.1 Flash-Lite — Agent Platform standard tier, global endpoint,
        # <=200K input context; text/image/video input (see GCP pricing tables).
        "gemini-3.1-flash-lite": {
            "input": 0.25 / 1_000_000,
            "output": 1.50 / 1_000_000,
            "cached_input": 0.025 / 1_000_000,
        },
        "gemini-2.5-flash": {
            "input": 0.30 / 1_000_000,
            "output": 2.50 / 1_000_000,
            "cached_input": 0.03 / 1_000_000,
        },
        "gemini-2.5-flash-lite": {
            "input": 0.10 / 1_000_000,
            "output": 0.40 / 1_000_000,
            "cached_input": 0.01 / 1_000_000,
        },
        "gemini-2.0-flash": {
            "input": 0.10 / 1_000_000,
            "output": 0.40 / 1_000_000,
            "cached_input": 0.01 / 1_000_000,
        },
        "gemini-1.5-flash": {
            "input": 0.075 / 1_000_000,
            "output": 0.30 / 1_000_000,
            "cached_input": 0.00937 / 1_000_000,  # 12.5% of input price
        },
        "default": {
            "input": 0.25 / 1_000_000,
            "output": 1.50 / 1_000_000,
            "cached_input": 0.025 / 1_000_000,
        },
    }

    def __init__(self, session: Session):
        self.session = session

    def log_usage(
        self,
        model_name: str,
        input_tokens: int,
        output_tokens: int,
        request_type: str = "extraction",
        cached_input_tokens: int = 0,
        *,
        status: str = "success",
        correlation_id: str | None = None,
        error_message: str | None = None,
        latency_ms: int | None = None,
    ):
        """Logs a single API request's token usage and estimated cost.

        Args:
            model_name: Model identifier (e.g. 'gemini-3.1-flash-lite').
            input_tokens: Total prompt tokens (includes cached tokens).
            output_tokens: Generated tokens.
            request_type: Tag for the request (e.g. 'extraction', 'classification').
            cached_input_tokens: Number of input tokens from cached context.
            status: success, failure, budget_blocked, or retry_exhausted.
            correlation_id: Optional request/event correlation id.
            error_message: Optional failure reason.
            latency_ms: Optional elapsed duration for the call.
                Cost = (input_tokens - cached_input_tokens) * input_rate
                      + cached_input_tokens * cached_input_rate
                      + output_tokens * output_rate
        """
        pricing = self.PRICING.get(model_name, self.PRICING["default"])

        # Separate cached and fresh input tokens
        fresh_input = max(0, input_tokens - cached_input_tokens)
        cached_input = min(input_tokens, cached_input_tokens)

        cost = 0.0 if status != "success" else (
            fresh_input * pricing["input"]
            + cached_input * pricing.get("cached_input", pricing["input"])
            + output_tokens * pricing["output"]
        )

        usage = ApiUsage(
            model_name=model_name,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost=cost,
            status=status,
            request_type=request_type,
            correlation_id=correlation_id,
            error_message=error_message,
            latency_ms=latency_ms,
            timestamp=datetime.utcnow(),
        )
        self.session.add(usage)
        self.session.commit()
        return usage

    def get_daily_usage(self):
        """Returns the total cost for today (US Eastern time window)."""
        today_start = _today_start_utc_naive()
        total_cost = self.session.query(func.sum(ApiUsage.cost)).filter(
            ApiUsage.timestamp >= today_start
        ).scalar() or 0.0
        return total_cost

    def get_todays_call_count(self) -> int:
        """Returns the number of API calls today (US Eastern time window)."""
        today_start = _today_start_utc_naive()
        return self.session.query(func.count(ApiUsage.id)).filter(  # pylint: disable=not-callable
            ApiUsage.timestamp >= today_start
        ).scalar() or 0

    def is_over_budget(self, daily_limit: float = 1.0):
        """Checks if the daily spend has exceeded the limit."""
        return self.get_daily_usage() >= daily_limit

    def clear_usage(self):
        """Deletes all usage logs."""
        try:
            self.session.query(ApiUsage).delete()
            self.session.commit()
            return True, "Usage logs cleared."
        except Exception as e:
            self.session.rollback()
            return False, str(e)

    def get_recent_usage(self, limit: int = 10):
        """Returns the most recent API calls."""
        return self.session.query(ApiUsage).order_by(ApiUsage.timestamp.desc()).limit(limit).all()

    def get_todays_token_stats(self):
        """Returns tuple (total_input, total_output) for today (US Eastern window)."""
        today_start = _today_start_utc_naive()

        result = self.session.query(
            func.sum(ApiUsage.input_tokens),
            func.sum(ApiUsage.output_tokens)
        ).filter(ApiUsage.timestamp >= today_start).first()

        return (result[0] or 0, result[1] or 0)
