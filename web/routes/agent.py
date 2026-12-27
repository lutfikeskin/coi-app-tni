"""In-app assistant JSON and streaming endpoints (same-origin, CSRF-protected)."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, FastAPI, Path, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from starlette.background import BackgroundTask

from core.application.agent.contracts import AgentUsage
from core.application.agent.service import AgentService, drain_background_tasks
from core.application.agent.store import PageContext, TurnCommand
from core.application.authorization import Capability
from core.application.context import RequestContext
from core.application.errors import (
    ApplicationValidationError,
    ForbiddenError,
    PayloadTooLargeError,
    ResourceNotFoundError,
)
from core.platform.bitrix_config import bitrix_portal_url
from integrations.bitrix.client import deal_url
from web.security.authorization import require_http_capability


@asynccontextmanager
async def _agent_lifespan(_app: FastAPI) -> AsyncIterator[None]:
    yield
    await drain_background_tasks()


router = APIRouter(prefix="/agent", tags=["agent"], lifespan=_agent_lifespan)

MAX_BODY_BYTES = 16 * 1024
MAX_INT4 = 2_147_483_647
PROTOCOL_VERSION = 1
_KEY = r"^[A-Za-z0-9_-]{16,64}$"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PageInput(_Strict):
    resource_type: Literal["policy", "customer"] | None = None
    resource_id: int | None = Field(default=None, gt=0, le=MAX_INT4)


class TurnInput(_Strict):
    message: str = Field(min_length=1, max_length=8000)
    expected_version: int = Field(ge=1, le=MAX_INT4)
    idempotency_key: str = Field(pattern=_KEY)
    page_context: PageInput = Field(default_factory=PageInput)

    @field_validator("message")
    @classmethod
    def _message(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Message must not be blank.")
        return value.strip()


class RenameInput(_Strict):
    title: str = Field(min_length=1, max_length=80)

    @field_validator("title")
    @classmethod
    def _title(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("Title must not be blank.")
        return cleaned


class ConfirmInput(_Strict):
    idempotency_key: str = Field(pattern=_KEY)


class EmptyInput(_Strict):
    pass


class FeedbackInput(_Strict):
    rating: Literal["up", "down"]
    comment: str | None = Field(default=None, max_length=500)


def agent_context(
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.AGENT_USE)),
) -> RequestContext:
    if not request.app.state.runtime.agent.current_settings().enabled:
        raise ForbiddenError("The assistant is turned off.", error_code="agent.disabled")
    return context


async def _service(request: Request, context: RequestContext) -> AgentService:
    web_session = request.state.web_session
    web_session_id = web_session.id if web_session is not None else None
    return await asyncio.to_thread(
        request.app.state.runtime.agent.service,
        context,
        web_session_id=web_session_id,
    )


def _too_large() -> PayloadTooLargeError:
    return PayloadTooLargeError("The message is too large.", error_code="agent.too_large")


async def _bounded_body(request: Request) -> bytes:
    """Read the request body without buffering more than ``MAX_BODY_BYTES``.

    A declared ``Content-Length`` above the cap is refused before any of the
    stream is consumed; otherwise the stream is read incrementally and abandoned
    as soon as the cumulative size crosses the cap.
    """
    declared = request.headers.get("content-length")
    if declared is not None:
        try:
            if int(declared) > MAX_BODY_BYTES:
                raise _too_large()
        except ValueError as exc:
            raise ApplicationValidationError(
                "The request is not valid.", error_code="agent.invalid_request"
            ) from exc
    buffer = bytearray()
    async for chunk in request.stream():
        buffer.extend(chunk)
        if len(buffer) > MAX_BODY_BYTES:
            raise _too_large()
    return bytes(buffer)


async def _body[T: BaseModel](request: Request, model: type[T]) -> T:
    raw = await _bounded_body(request)
    try:
        return model.model_validate_json(raw or b"{}")
    except ValidationError as exc:
        raise ApplicationValidationError(
            "The request is not valid.", error_code="agent.invalid_request"
        ) from exc


def _json(payload, status_code: int = 200) -> JSONResponse:
    return JSONResponse(
        json.loads(json.dumps(payload, default=str)),
        status_code=status_code,
        headers={"Cache-Control": "no-store"},
    )


def _check_id(value: str) -> str:
    try:
        canonical = str(uuid.UUID(value))
    except (ValueError, AttributeError):
        raise ApplicationValidationError(
            "Unknown identifier.", error_code="agent.invalid_id"
        ) from None
    if canonical != value.lower():
        raise ApplicationValidationError("Unknown identifier.", error_code="agent.invalid_id")
    return canonical


@router.get("/sessions")
async def list_sessions(request: Request, context: RequestContext = Depends(agent_context)):
    service = await _service(request, context)
    return _json({"sessions": await service.list_sessions()})


@router.post("/sessions")
async def create_session(request: Request, context: RequestContext = Depends(agent_context)):
    await _body(request, EmptyInput)
    service = await _service(request, context)
    return _json(await service.create_session(), status_code=201)


@router.get("/sessions/{session_id}")
async def load_session(
    session_id: str, request: Request, context: RequestContext = Depends(agent_context)
):
    service = await _service(request, context)
    return _json(await service.load_session(_check_id(session_id)))


@router.post("/sessions/{session_id}/title")
async def rename_session(
    session_id: str, request: Request, context: RequestContext = Depends(agent_context)
):
    body = await _body(request, RenameInput)
    service = await _service(request, context)
    return _json(await service.rename_session(_check_id(session_id), body.title))


@router.delete("/sessions/{session_id}")
async def delete_session(
    session_id: str, request: Request, context: RequestContext = Depends(agent_context)
):
    service = await _service(request, context)
    await service.delete_session(_check_id(session_id))
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.get("/sessions/{session_id}/runs/{run_id}")
async def run_status(
    session_id: str,
    run_id: str,
    request: Request,
    context: RequestContext = Depends(agent_context),
):
    service = await _service(request, context)
    return _json(await service.run_status(_check_id(session_id), _check_id(run_id)))


@router.post("/sessions/{session_id}/runs/{run_id}/cancel")
async def cancel_run(
    session_id: str,
    run_id: str,
    request: Request,
    context: RequestContext = Depends(agent_context),
):
    await _body(request, EmptyInput)
    service = await _service(request, context)
    return _json(await service.cancel_run(_check_id(session_id), _check_id(run_id)))


@router.get("/hints/{resource_type}/{resource_id}")
async def hints(
    resource_type: Literal["policy", "customer"],
    resource_id: Annotated[int, Path(gt=0, le=MAX_INT4)],
    request: Request,
    context: RequestContext = Depends(agent_context),
):
    service = await _service(request, context)
    return _json({"hints": await service.page_hints(resource_type, resource_id)})


@router.get("/crm/deals/{deal_id}")
def crm_deal_redirect(
    deal_id: Annotated[int, Path(gt=0, le=MAX_INT4)],
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.BITRIX_READ)),
):
    """Server-built link to the Bitrix deal; the model never supplies URLs.

    Assistant answers are the only source of these links, so they stop working
    with the assistant (audit I4).
    """

    if not request.app.state.runtime.agent.current_settings().enabled:
        raise ForbiddenError("The assistant is turned off.", error_code="agent.disabled")
    url = deal_url(bitrix_portal_url(request.app.state.runtime.settings), str(deal_id))
    if not url:
        raise ResourceNotFoundError("Bitrix is not connected.", error_code="crm.not_configured")
    return RedirectResponse(url, status_code=303)


@router.post("/sessions/{session_id}/runs/{run_id}/feedback")
async def run_feedback(
    session_id: str,
    run_id: str,
    request: Request,
    context: RequestContext = Depends(agent_context),
):
    body = await _body(request, FeedbackInput)
    service = await _service(request, context)
    return _json(
        await service.set_feedback(
            _check_id(session_id), _check_id(run_id), body.rating, body.comment
        )
    )


@router.post("/sessions/{session_id}/actions/{action_id}/confirm")
async def confirm_action(
    session_id: str,
    action_id: str,
    request: Request,
    context: RequestContext = Depends(agent_context),
):
    body = await _body(request, ConfirmInput)
    service = await _service(request, context)
    result = await service.confirm_action(
        _check_id(session_id), _check_id(action_id), body.idempotency_key
    )
    return _json(result)


def _frame(sequence: int, run_id: str | None, event: dict) -> str:
    kind = event["type"]
    data = {key: value for key, value in event.items() if key != "type"}
    envelope = {
        "protocol_version": PROTOCOL_VERSION,
        "run_id": run_id,
        "sequence": sequence,
        "type": kind,
        "data": data,
    }
    return f"id: {sequence}\nevent: {kind}\ndata: {json.dumps(envelope, default=str)}\n\n"


@router.post("/sessions/{session_id}/turns")
async def create_turn(
    session_id: str, request: Request, context: RequestContext = Depends(agent_context)
):
    body = await _body(request, TurnInput)
    service = await _service(request, context)
    command = TurnCommand(
        message=body.message,
        expected_version=body.expected_version,
        idempotency_key=body.idempotency_key,
        page_context=PageContext(body.page_context.resource_type, body.page_context.resource_id),
    )
    admission = await service.admit(_check_id(session_id), command)
    if admission.duplicate:
        return _json(
            {
                "duplicate": True,
                "run_id": admission.run_id,
                "status": admission.status,
                "version": admission.version,
            }
        )

    stream = service.stream(admission, command)
    started = False

    async def events() -> AsyncIterator[str]:
        nonlocal started
        started = True
        sequence = 0
        try:
            async for event in stream:
                sequence += 1
                yield _frame(sequence, admission.run_id, event)
        finally:
            await stream.aclose()

    events_gen = events()

    async def close_events() -> None:
        await events_gen.aclose()
        if not started:
            await service._finalize_run(
                admission.run_id,
                admission.fence,
                "agent unstarted run finalization failed",
                status="cancelled",
                error_code="agent.cancelled",
                usage=AgentUsage(),
            )

    return StreamingResponse(
        events_gen,
        media_type="text/event-stream",
        background=BackgroundTask(close_events),
        headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
            "X-Content-Type-Options": "nosniff",
        },
    )
