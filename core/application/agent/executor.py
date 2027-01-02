"""The only path from a model tool call to application code.

Sequence per call: resolve a registered tool the caller may see, validate the
arguments strictly, re-check access and capabilities, run the handler inside
its own short unit of work, then return a bounded, JSON-safe envelope. A
``read`` tool runs in a read-only PostgreSQL transaction; only ``prepare``
tools may commit. The database session is closed before this
function returns, so it is never open while the model is working.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Collection
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.orm import Session

from core import business_time
from core.application.agent.access import require_agent_access
from core.application.agent.contracts import (
    PreparedAction,
    RemoteStep,
    ToolCall,
    ToolResult,
    ToolSpec,
)
from core.application.agent.logs import log_failure
from core.application.agent.masking import mask_text
from core.application.agent.registry import FeatureRegistry
from core.application.authorization import Capability, require_capability
from core.application.context import RequestContext
from core.application.errors import (
    ApplicationError,
    ApplicationValidationError,
    ConflictError,
    ForbiddenError,
    ResourceNotFoundError,
)

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1
STATEMENT_TIMEOUT_MS = 5000
# Re-checks access in the tool's transaction; returns the current capabilities.
CheckActive = Callable[[Session], Collection[Capability]]


@dataclass(frozen=True)
class ToolOutcome:
    """What the coordinator records; ``envelope`` is what the model sees."""

    tool_name: str
    status: str
    envelope: dict[str, Any]
    evidence: tuple[dict[str, Any], ...] = ()
    action: PreparedAction | None = None
    effect: str = "read"


def _json_default(value: Any) -> Any:
    if isinstance(value, datetime):
        return business_time.to_eastern(value).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (set, frozenset, tuple)):
        return list(value)
    return str(value)


def to_json_safe(value: Any) -> Any:
    return json.loads(json.dumps(value, default=_json_default, ensure_ascii=False))


def _failure(name: str, status: str, message: str, **details: Any) -> ToolOutcome:
    envelope = {"schema_version": SCHEMA_VERSION, "status": status, "message": message}
    envelope.update(details)
    return ToolOutcome(tool_name=name, status=status, envelope=envelope)


def _validation_details(exc: ValidationError) -> list[dict[str, str]]:
    # Echo locations and messages, never the submitted values.
    return [
        {"field": ".".join(str(part) for part in error["loc"]) or "input", "problem": error["msg"]}
        for error in exc.errors(include_input=False, include_url=False)[:8]
    ]


def configure_tool_transaction(session: Session, *, read_only: bool = True) -> None:
    """Apply standard read-only and statement-timeout guards on PostgreSQL sessions."""

    if session.get_bind().dialect.name == "postgresql":
        if read_only:
            session.execute(text("SET TRANSACTION READ ONLY"))
        session.execute(text(f"SET LOCAL statement_timeout = {STATEMENT_TIMEOUT_MS}"))


class ToolExecutor:
    def __init__(
        self,
        registry: FeatureRegistry,
        unit_of_work: Callable[[], Any],
        runtime: Any = None,
    ) -> None:
        self._registry = registry
        self._unit_of_work = unit_of_work
        self._runtime = runtime

    def execute(
        self,
        name: str,
        arguments: Any,
        *,
        context: RequestContext,
        allowed: Collection[str],
        agent_session_id: str | None = None,
        check_active: CheckActive | None = None,
    ) -> ToolOutcome:
        spec = self._registry.get(name)
        if spec is None or name not in allowed:
            return _failure(name, "unknown_tool", "That tool is not available.")
        if not isinstance(arguments, dict):
            return _failure(name, "invalid_arguments", "Tool arguments must be an object.")
        try:
            args = spec.input_model.model_validate(arguments)
        except ValidationError as exc:
            return _failure(
                name,
                "invalid_arguments",
                "Correct the arguments and try again.",
                errors=_validation_details(exc),
            )
        try:
            require_agent_access(context)
            for capability in spec.capabilities:
                require_capability(context, capability)
            result = self._run(spec, args, context, agent_session_id, check_active)
        except ForbiddenError:
            return _failure(name, "unavailable", "That information is not available to you.")
        except ResourceNotFoundError:
            return _failure(name, "not_found", "No matching record is available.")
        except (ApplicationValidationError, ConflictError) as exc:
            # Application errors carry client-safe text by contract.
            return _failure(name, "rejected", exc.detail, error_code=exc.error_code)
        except ApplicationError as exc:
            return _failure(
                name,
                "unavailable",
                "The request could not be completed.",
                error_code=exc.error_code,
            )
        except Exception as exc:
            log_failure(logger, "agent tool failed", exc, agent_tool=name)
            return _failure(name, "tool_failed", "The tool failed. Try a narrower request.")
        return self._envelope(spec, result)

    def _run(
        self,
        spec: ToolSpec,
        args: Any,
        context: RequestContext,
        agent_session_id: str | None,
        check_active: CheckActive | None,
    ) -> ToolResult:
        with self._unit_of_work() as uow:
            session = uow.session
            configure_tool_transaction(session, read_only=spec.effect == "read")
            if check_active is not None:
                # The role may have changed since the reply started: require this
                # tool's capabilities from what the account holds now.
                granted = check_active(session)
                if any(capability not in granted for capability in spec.capabilities):
                    raise ForbiddenError(
                        "You no longer have permission for this.",
                        error_code="auth.missing_capability",
                    )
            result = spec.handler(
                ToolCall(
                    session=session,
                    context=context,
                    runtime=self._runtime,
                    agent_session_id=agent_session_id,
                ),
                args,
            )
            if spec.effect != "read":
                uow.commit()
        # Provider calls never run inside an open database transaction.
        if isinstance(result, RemoteStep):
            result = result.run()
        return result

    def _envelope(self, spec: ToolSpec, result: ToolResult) -> ToolOutcome:
        evidence = tuple(item.as_dict() for item in result.evidence)
        envelope: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "status": result.status,
            "observed_at": datetime.now(UTC).replace(microsecond=0).isoformat(),
            "data": result.data,
            "evidence": list(evidence),
            "has_more": result.has_more,
            # A paged tool may also return a non-pageable batch.
            "next_page": (
                result.page + 1
                if result.has_more
                and result.page is not None
                and "page" in spec.input_model.model_fields
                else None
            ),
        }
        if result.limitations:
            envelope["limitations"] = list(result.limitations)
        if result.action is not None:
            envelope["confirmation"] = {
                "required": True,
                "summary": result.action.summary,
                "expires_in_seconds": result.action.expires_in_seconds,
                "note": "The person confirms with the button shown by the application.",
            }
        envelope = to_json_safe(envelope)
        # Tools mask the identifier fields they return; this also masks any email
        # address left in what the model reads (free text, staff addresses, the
        # confirmation card's recipients). The staged action keeps full values.
        # CRM data is customer-editable everywhere (titles, names, stages), so
        # VINs are masked in all of it, policy-number fields aside.
        envelope["data"] = mask_text(envelope["data"], vins=spec.name.startswith("crm_"))
        if "confirmation" in envelope:
            # The model's copy of the card; the card itself shows full values.
            # VINs too: a COI's standard wording lists them.
            envelope["confirmation"]["summary"] = mask_text(
                envelope["confirmation"]["summary"], vins=True
            )
        size = len(json.dumps(envelope, ensure_ascii=False).encode("utf-8"))
        if size > spec.result_byte_limit:
            return ToolOutcome(
                tool_name=spec.name,
                status="result_too_large",
                envelope={
                    "schema_version": SCHEMA_VERSION,
                    "status": "result_too_large",
                    "message": "Request a smaller page, a lower limit or fewer sections.",
                },
                evidence=evidence,
                effect=spec.effect,
            )
        return ToolOutcome(
            tool_name=spec.name,
            status=result.status,
            envelope=envelope,
            evidence=evidence,
            action=result.action,
            effect=spec.effect,
        )
