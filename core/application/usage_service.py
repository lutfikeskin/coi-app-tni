"""API usage metering and budget tracking."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import ClassVar
from zoneinfo import ZoneInfo

from sqlalchemy import func
from sqlalchemy.orm import Session

from core.database import ApiUsage

EASTERN = ZoneInfo("America/New_York")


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
        pricing = self.PRICING.get(model_name, self.PRICING["default"])

        fresh_input = max(0, input_tokens - cached_input_tokens)
        cached_input = min(input_tokens, cached_input_tokens)

        cost = (
            0.0
            if status != "success"
            else (
                fresh_input * pricing["input"]
                + cached_input * pricing.get("cached_input", pricing["input"])
                + output_tokens * pricing["output"]
            )
        )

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
