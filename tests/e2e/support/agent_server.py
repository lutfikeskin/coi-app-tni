"""Start the real web app with a scripted fake model for assistant browser tests.

Test-only launcher: production code has no fake-model switch. Usage:
    python tests/e2e/support/agent_server.py <port>
The database comes from SQLITE_DB_PATH; AGENT_ENABLED/AGENT_MODEL must be set.
"""

from __future__ import annotations

import asyncio
import json
import sys
from contextlib import asynccontextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

import uvicorn
from pydantic_ai.exceptions import ContentFilterError
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from integrations.agent.pydantic_runtime import PydanticAIRuntime
from web.app import create_app


def _returned(messages):
    return [
        part for message in messages for part in message.parts if part.part_kind == "tool-return"
    ]


def _prompt(messages) -> str:
    for message in reversed(messages):
        for part in message.parts:
            if part.part_kind == "user-prompt":
                return str(part.content).lower()
    return ""


async def scripted(messages, info):
    """Deterministic behaviour keyed on the latest user text."""

    prompt, returned = _prompt(messages), _returned(messages)
    if "decline" in prompt:
        # Text, then a refusal (Claude's stop_reason "refusal" after streamed text).
        yield "Here is the start of an answer"
        await asyncio.sleep(1.0)
        raise ContentFilterError("Content filter triggered.")
    if "twice" in prompt:
        # The same certificate prepared twice: the second card replaces the first.
        if not returned:
            yield {
                0: DeltaToolCall(
                    name="policy_search", json_args=json.dumps({"query": "9300217157"})
                )
            }
            return
        if len(returned) < 3:
            policy_id = returned[0].content["data"]["policies"][0]["policy_id"]
            args = {"policy_id": policy_id, "holder_name": "HH EXPRESS INC"}
            yield {0: DeltaToolCall(name="coi_prepare", json_args=json.dumps(args))}
            return
        yield "Prepared it again. Use the newer card."
        return
    if "coi" in prompt:
        if not returned:
            yield {
                0: DeltaToolCall(
                    name="policy_search", json_args=json.dumps({"query": "9300217157"})
                )
            }
            return
        if len(returned) == 1:
            policy_id = returned[0].content["data"]["policies"][0]["policy_id"]
            args = {"policy_id": policy_id, "holder_name": "HH EXPRESS INC"}
            await asyncio.sleep(0.8)  # keep the run open so the card starts disabled
            yield {0: DeltaToolCall(name="coi_prepare", json_args=json.dumps(args))}
            return
        await asyncio.sleep(0.8)
        yield "Prepared. Press **Generate COI** to create the PDF."
        return
    if not returned:
        yield {0: DeltaToolCall(name="policy_search", json_args=json.dumps({"query": "Rebber"}))}
        return
    for chunk in ("Found **2 policies** for Rebber:\n\n", "- 9300217157\n", "- CG-7713\n"):
        await asyncio.sleep(0.05)
        yield chunk


def main() -> None:
    port = int(sys.argv[1])
    app = create_app()
    original = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application):
        async with original(application):
            application.state.runtime.agent.runtime_factory = lambda settings: PydanticAIRuntime(
                FunctionModel(stream_function=scripted)
            )
            yield

    app.router.lifespan_context = lifespan
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
