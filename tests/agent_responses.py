"""Synthetic OpenAI Responses streams for offline web and Bitrix integration tests."""

import json

import httpx2


def _stream(index, reply):
    response = {
        "id": f"resp_{index}",
        "model": "gpt-6-luna",
        "object": "response",
        "created_at": 1800000000,
        "status": "in_progress",
        "output": [],
    }
    events = [{"type": "response.created", "response": response}]
    output = []
    if isinstance(reply, tuple):
        name, args = reply
        reasoning = {
            "type": "reasoning",
            "id": f"rs_{index}",
            "summary": [],
            "encrypted_content": "opaque-test-state",
        }
        output.append(reasoning)
        events.append({"type": "response.output_item.done", "output_index": 0, "item": reasoning})
        item = {
            "type": "function_call",
            "id": f"fc_{index}",
            "call_id": f"call_{index}",
            "name": name,
            "arguments": json.dumps(args),
            "status": "completed",
        }
    else:
        item = {
            "type": "message",
            "id": f"msg_{index}",
            "role": "assistant",
            "status": "completed",
            "content": [{"type": "output_text", "text": reply, "annotations": []}],
        }
        events.append(
            {
                "type": "response.output_text.delta",
                "item_id": item["id"],
                "output_index": 0,
                "content_index": 0,
                "delta": reply,
                "logprobs": [],
            }
        )
    events.append({"type": "response.output_item.done", "output_index": len(output), "item": item})
    output.append(item)
    usage = {
        "input_tokens": 2000,
        "output_tokens": 100,
        "total_tokens": 2100,
        "input_tokens_details": {"cached_tokens": 1000, "cache_write_tokens": 400},
        "output_tokens_details": {"reasoning_tokens": 30},
    }
    events.append(
        {
            "type": "response.completed",
            "response": dict(response, status="completed", output=output, usage=usage),
        }
    )
    return "".join(
        f"event: {e['type']}\ndata: {json.dumps(dict(e, sequence_number=i))}\n\n"
        for i, e in enumerate(events)
    ).encode()


def mock_responses(monkeypatch, *replies):
    """Intercept the SDK at HTTP, including its token-count endpoint and retries."""
    sent, queue = [], iter(replies)

    async def send(self, request, **kwargs):
        assert request.url.host == "api.openai.com"
        assert request.method == "POST"
        body = json.loads(request.content)
        sent.append((request.url.path, body))
        if request.url.path == "/v1/responses/input_tokens":
            return httpx2.Response(200, request=request, json={"input_tokens": 2000})
        assert request.url.path == "/v1/responses"
        reply = next(queue)
        if isinstance(reply, int):
            error = {"error": {"message": "private provider detail", "type": "api_error"}}
            return httpx2.Response(reply, request=request, json=error)
        if reply is TimeoutError:
            raise httpx2.ReadTimeout("private provider detail", request=request)
        return httpx2.Response(
            200,
            request=request,
            headers={"content-type": "text/event-stream"},
            content=_stream(len(sent), reply),
        )

    monkeypatch.setattr(httpx2.AsyncClient, "send", send)
    monkeypatch.setenv("OPENAI_BASE_URL", "https://untrusted.invalid")
    return sent


def mark_anthropic_history(db, run, *, model="claude-haiku-5-5"):
    """Give a completed synthetic turn the legacy codec, reasoning and tool call."""
    from core.agent_models import AgentSession
    from integrations.agent.pydantic_runtime import CODEC

    session = db.get(AgentSession, run.session_id)
    session.model, session.codec, run.codec = model, CODEC, CODEC
    run.manifest = {"model": model, "limits": {"provider": "anthropic"}}
    run.native_history = [
        {"kind": "request", "parts": [{"part_kind": "user-prompt", "content": "legacy prompt"}]},
        {
            "kind": "response",
            "provider_name": "anthropic",
            "parts": [
                {"part_kind": "thinking", "signature": "legacy signature", "content": ""},
                {
                    "part_kind": "tool-call",
                    "tool_name": "business_overview",
                    "args": {},
                    "tool_call_id": "toolu_old",
                },
            ],
        },
        {
            "kind": "request",
            "parts": [
                {
                    "part_kind": "tool-return",
                    "tool_name": "business_overview",
                    "content": {},
                    "tool_call_id": "toolu_old",
                },
            ],
        },
        {
            "kind": "response",
            "provider_name": "anthropic",
            "parts": [{"part_kind": "text", "content": "legacy answer"}],
        },
    ]
