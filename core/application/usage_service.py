"""API usage metering and budget tracking."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import ClassVar
from zoneinfo import ZoneInfo

from sqlalchemy import func, text
from sqlalchemy.orm import Session

from core.database import ApiUsage

EASTERN = ZoneInfo("America/New_York")
# Serializes budget check-and-reserve across workers on PostgreSQL.
BUDGET_LOCK_KEY = "extraction_budget"
RESERVED_STATUS = "reserved"


@dataclass(frozen=True)
class UsageLogEntry:
    timestamp: datetime
    model_name: str | None
    request_type: str | None
    cost: float


def _today_start_utc_naive() -> datetime:
    """Returns the UTC equivalent (naive) of midnight today in US Eastern time."""
    now_et = datetime.now(EASTERN)
    midnight_et = now_et.replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight_et.astimezone(ZoneInfo("UTC")).replace(tzinfo=None)


class UsageService:
    PRICING: ClassVar[dict[str, dict[str, float]]] = {
        "gemini-3.5-flash-lite": {
            "input": 0.30 / 1_000_000,
            "output": 2.50 / 1_000_000,
            "cached_input": 0.03 / 1_000_000,
        },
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
            "cached_input": 0.00937 / 1_000_000,
        },
        "default": {
            "input": 0.25 / 1_000_000,
            "output": 1.50 / 1_000_000,
            "cached_input": 0.025 / 1_000_000,
        },
    }

    def __init__(self, session: Session):
        self.session = session

    def _cost_for(
        self,
        model_name: str,
        input_tokens: int,
        output_tokens: int,
        cached_input_tokens: int,
        status: str,
    ) -> float:
        if status != "success":
            return 0.0
        pricing = self.PRICING.get(model_name, self.PRICING["default"])
        fresh_input = max(0, input_tokens - cached_input_tokens)
        cached_input = min(input_tokens, cached_input_tokens)
        return (
            fresh_input * pricing["input"]
            + cached_input * pricing.get("cached_input", pricing["input"])
            + output_tokens * pricing["output"]
        )

    def _lock_budget(self) -> None:
        """Take a transaction-scoped advisory lock on PostgreSQL; no-op elsewhere."""
        bind = self.session.get_bind()
        if getattr(getattr(bind, "dialect", None), "name", "") == "postgresql":
            self.session.execute(
                text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": BUDGET_LOCK_KEY}
            )

    def reserve_usage(
        self,
        *,
        model_name: str,
        request_type: str,
        correlation_id: str | None,
        daily_limit: float,
        reserved_cost: float,
    ) -> ApiUsage | None:
        """Check the budget and reserve ``reserved_cost`` in one transaction.

        Committed spend and open reservations are summed under the budget lock,
        so concurrent callers cannot all pass the check. Returns the reserved
        row, or None when the day's budget is already spent. The caller must
        settle or release the row after the provider call.
        """
        self._lock_budget()
        if self.get_daily_usage() >= daily_limit:
            self.session.rollback()
            return None
        usage = ApiUsage(
            model_name=model_name,
            input_tokens=0,
            cached_input_tokens=0,
            output_tokens=0,
            total_tokens=0,
            cost=float(reserved_cost),
            status=RESERVED_STATUS,
            request_type=request_type,
            correlation_id=correlation_id,
            timestamp=datetime.utcnow(),
        )
        self.session.add(usage)
        self.session.commit()
        return usage

    def settle_usage(
        self,
        reservation_id: int,
        *,
        model_name: str,
        input_tokens: int,
        output_tokens: int,
        request_type: str = "extraction",
        cached_input_tokens: int = 0,
        total_tokens: int | None = None,
        status: str = "success",
        correlation_id: str | None = None,
        error_message: str | None = None,
        latency_ms: int | None = None,
    ):
        """Replace a reservation with the call's real outcome and cost."""
        usage = self.session.get(ApiUsage, reservation_id)
        if usage is None:
            # The reservation is gone (purged or never committed); keep the
            # accounting by recording the outcome as a fresh row.
            return self.log_usage(
                model_name,
                input_tokens,
                output_tokens,
                request_type,
                cached_input_tokens,
                total_tokens,
                status=status,
                correlation_id=correlation_id,
                error_message=error_message,
                latency_ms=latency_ms,
            )
        usage.model_name = model_name
        usage.input_tokens = input_tokens
        usage.cached_input_tokens = cached_input_tokens
        usage.output_tokens = output_tokens
        usage.total_tokens = (
            total_tokens if total_tokens is not None else input_tokens + output_tokens
        )
        usage.cost = self._cost_for(
            model_name, input_tokens, output_tokens, cached_input_tokens, status
        )
        usage.status = status
        usage.request_type = request_type
        usage.correlation_id = correlation_id
        usage.error_message = error_message
        usage.latency_ms = latency_ms
        self.session.commit()
        return usage

    def expire_stale_reservations(
        self, *, max_age: timedelta = timedelta(hours=1), now: datetime | None = None
    ) -> int:
        """Settle reservations left behind by a process that died mid-call.

        A reservation older than ``max_age`` (well past the provider timeout and
        the Celery hard limit) can no longer be settled by its caller. It is
        recorded as ``interrupted`` with zero cost so it stops counting against
        the day's budget while the attempt stays visible.
        """
        cutoff = (now or datetime.utcnow()) - max_age
        updated = (
            self.session.query(ApiUsage)
            .filter(ApiUsage.status == RESERVED_STATUS, ApiUsage.timestamp < cutoff)
            .update(
                {ApiUsage.status: "interrupted", ApiUsage.cost: 0.0},
                synchronize_session=False,
            )
        )
        self.session.commit()
        return int(updated or 0)

    def release_usage(self, reservation_id: int) -> None:
        """Drop a reservation for a call that never produced billable work."""
        usage = self.session.get(ApiUsage, reservation_id)
        if usage is not None:
            self.session.delete(usage)
        self.session.commit()

    def log_usage(
        self,
        model_name: str,
        input_tokens: int,
        output_tokens: int,
        request_type: str = "extraction",
        cached_input_tokens: int = 0,
        total_tokens: int | None = None,
        *,
        status: str = "success",
        correlation_id: str | None = None,
        error_message: str | None = None,
        latency_ms: int | None = None,
    ):
        cost = self._cost_for(model_name, input_tokens, output_tokens, cached_input_tokens, status)

        usage = ApiUsage(
            model_name=model_name,
            input_tokens=input_tokens,
            cached_input_tokens=cached_input_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens if total_tokens is not None else input_tokens + output_tokens,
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
        today_start = _today_start_utc_naive()
        total_cost = (
            self.session.query(func.sum(ApiUsage.cost))
            .filter(ApiUsage.timestamp >= today_start)
            .scalar()
            or 0.0
        )
        return total_cost

    def get_today_summary(self) -> tuple[float, int]:
        """Return today's cost and call count with one database round trip."""
        today_start = _today_start_utc_naive()
        total_cost, call_count = (
            self.session.query(func.sum(ApiUsage.cost), func.count(ApiUsage.id))
            .filter(ApiUsage.timestamp >= today_start)
            .one()
        )
        return float(total_cost or 0.0), int(call_count or 0)

    def get_todays_call_count(self) -> int:
        today_start = _today_start_utc_naive()
        return (
            self.session.query(func.count(ApiUsage.id))
            .filter(  # pylint: disable=not-callable
                ApiUsage.timestamp >= today_start
            )
            .scalar()
            or 0
        )

    def is_over_budget(self, daily_limit: float = 1.0):
        return self.get_daily_usage() >= daily_limit

    def clear_usage(self):
        try:
            self.session.query(ApiUsage).delete()
            self.session.commit()
            return True, "Usage logs cleared."
        except Exception as e:
            self.session.rollback()
            return False, str(e)

    def get_recent_usage(self, limit: int = 10):
        rows = (
            self.session.query(
                ApiUsage.timestamp,
                ApiUsage.model_name,
                ApiUsage.request_type,
                ApiUsage.cost,
            )
            .order_by(ApiUsage.timestamp.desc())
            .limit(limit)
            .all()
        )
        return [
            UsageLogEntry(
                timestamp=row.timestamp,
                model_name=row.model_name,
                request_type=row.request_type,
                cost=row.cost or 0.0,
            )
            for row in rows
        ]

    def get_todays_token_stats(self):
        today_start = _today_start_utc_naive()

        result = (
            self.session.query(
                func.sum(ApiUsage.input_tokens),
                func.sum(ApiUsage.output_tokens),
            )
            .filter(ApiUsage.timestamp >= today_start)
            .first()
        )

        return (result[0] or 0, result[1] or 0)
