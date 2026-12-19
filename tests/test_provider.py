"""Run the real adapter against a local HTTP transport, never a provider account."""

import asyncio
import json
import logging

import httpx
import pytest

from imhear_agent.clients.llm import (
    LLMError,
    LLMErrorCode,
    LLMRequest,
    Message,
    ToolDefinition,
)
from imhear_agent.clients.provider import ChatCompletionsClient
from imhear_agent.clients.settings import LLMSettings
from imhear_agent.schemas.common import Contract

REQUEST = LLMRequest(
    messages=(
        Message(role="system", content="요약"),
        Message(role="user", content="private-question"),
    )
)
TOOL = ToolDefinition(name="lookup", description="검색", parameters={"type": "object"})
SETTINGS = LLMSettings(api_key="fake-key", base_url="https://example.invalid/proxy/v1")


class Summary(Contract):
    title: str
    count: int | None = None


def envelope(content="private-output", *, finish="stop", **extra):
    return {
        "model": "fixture-snapshot",
        "choices": [
            {
                "finish_reason": finish,
                "message": {"role": "assistant", "content": content, **extra},
            }
        ],
        "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
    }


def tool_call(id="1", name="lookup", arguments='{"keyword":" 공시 "}'):
    return {"id": id, "type": "function", "function": {"name": name, "arguments": arguments}}


def run(handler, *, request=REQUEST, schema=None, settings=SETTINGS):
    async def invoke():
        async with ChatCompletionsClient(
            settings, transport=httpx.MockTransport(handler)
        ) as client:
            if schema:
                return await client.generate_structured(request, schema=schema)
            return await client.generate(request)

    return asyncio.run(invoke())


def test_text_request_metadata_and_logs(caplog):
    caplog.set_level(logging.INFO)

    def handler(req):
        assert req.method == "POST"
        assert str(req.url) == "https://example.invalid/proxy/v1/chat/completions"
        assert req.headers["authorization"] == "Bearer fake-key"
        assert json.loads(req.content) == {
            "model": "gpt-4.1-mini",
            "store": False,
            "max_completion_tokens": 1024,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": "요약"},
                {"role": "user", "content": "private-question"},
            ],
        }
        return httpx.Response(200, json=envelope())

    reply = run(handler)
    assert reply.model == "fixture-snapshot" and reply.message.content == "private-output"
    assert reply.usage.input_tokens == 11 and reply.usage.output_tokens == 7
    assert reply.latency_ms >= 0
    assert "status=SUCCESS" in caplog.text and "inputTokens=11 outputTokens=7" in caplog.text
    assert "private-" not in caplog.text and "fake-key" not in caplog.text


def test_structured():
    def handler(req):
        body = json.loads(req.content)
        assert "tools" not in body and "temperature" not in body
        assert body["model"] == "requested"
        fmt = body["response_format"]
        assert fmt["type"] == "json_schema" and fmt["json_schema"]["strict"]
        schema = fmt["json_schema"]["schema"]
        assert not schema["additionalProperties"]
        assert schema["required"] == ["title", "count"]
        assert "default" not in schema["properties"]["count"]
        return httpx.Response(200, json=envelope('{"title":"제목","count":null}'))

    response = run(
        handler,
        schema=Summary,
        request=LLMRequest(messages=REQUEST.messages, model="requested", tools=(TOOL,)),
        settings=SETTINGS.model_copy(update={"temperature": None}),
    )
    assert response.result == Summary(title="제목")
    assert response.usage.output_tokens == 7


@pytest.mark.parametrize("content", ["broken", '{"title":1}', '{"title":"x","count":"3"}'])
def test_final_schema_failure_not_logged_as_success(content, caplog):
    caplog.set_level(logging.INFO)
    with pytest.raises(LLMError) as exc:
        run(lambda req: httpx.Response(200, json=envelope(content)), schema=Summary)
    assert exc.value.code == LLMErrorCode.INVALID_RESPONSE
    assert "status=INVALID_LLM_RESPONSE" in caplog.text and "status=SUCCESS" not in caplog.text


def test_multiple_calls_and_followup():
    first = LLMRequest(messages=REQUEST.messages, tools=(TOOL,))
    calls = [tool_call(), tool_call("2")]

    def handler(req):
        body = json.loads(req.content)
        assert body["tools"] == [{"type": "function", "function": TOOL.model_dump()}]
        return httpx.Response(200, json=envelope("조회", finish="tool_calls", tool_calls=calls))

    ask = run(handler, request=first).message
    assert ask.content == "조회"
    assert [call.id for call in ask.tool_calls] == ["1", "2"]
    assert ask.tool_calls[0].arguments == {"keyword": " 공시 "}
    results = tuple(Message(role="tool", tool_call_id=c.id, content="{}") for c in ask.tool_calls)

    def followup(req):
        messages = json.loads(req.content)["messages"]
        assert messages[-3]["role"] == "assistant"
        for item in messages[-3]["tool_calls"]:
            assert json.loads(item["function"]["arguments"]) == {"keyword": " 공시 "}
        assert [item["tool_call_id"] for item in messages[-2:]] == ["1", "2"]
        reply = envelope()
        del reply["usage"]
        return httpx.Response(200, json=reply)

    response = run(followup, request=LLMRequest(messages=(*first.messages, ask, *results)))
    assert response.usage is None


@pytest.mark.parametrize(
    "bad",
    [
        {},
        envelope(None),
        envelope(finish="length"),
        envelope(finish="content_filter"),
        envelope(refusal="private"),
        envelope(finish="tool_calls"),
        envelope(tool_calls=[tool_call()]),
        envelope(finish="tool_calls", tool_calls=[tool_call(name="forbidden")]),
        envelope(finish="tool_calls", tool_calls=[tool_call(), tool_call()]),
        *[
            envelope(finish="tool_calls", tool_calls=[tool_call(arguments=a)])
            for a in ("bad", "[]", '{"a":1,"a":2}', '{"a":NaN}')
        ],
    ],
)
def test_invalid_response(bad):
    with pytest.raises(LLMError) as exc:
        run(
            lambda req: httpx.Response(200, json=bad),
            request=LLMRequest(messages=REQUEST.messages, tools=(TOOL,)),
        )
    assert exc.value.code == LLMErrorCode.INVALID_RESPONSE and not exc.value.retryable


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (401, "LLM_FAILED"),
        (403, "LLM_FAILED"),
        (400, "LLM_FAILED"),
        (429, "LLM_UNAVAILABLE"),
        (500, "LLM_UNAVAILABLE"),
        (503, "LLM_UNAVAILABLE"),
        (504, "LLM_TIMEOUT"),
        (307, "LLM_FAILED"),
    ],
)
def test_http_failure_single_attempt(status, code, caplog):
    caplog.set_level(logging.INFO)
    attempts = []

    def handler(req):
        attempts.append(req)
        return httpx.Response(
            status, text="private-error", headers={"location": "https://else.invalid"}
        )

    with pytest.raises(LLMError) as exc:
        run(handler)
    assert len(attempts) == 1 and exc.value.code == code
    assert exc.value.retryable == (code != "LLM_FAILED")
    assert "private" not in str(exc.value) + caplog.text


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (httpx.ReadTimeout, "LLM_TIMEOUT"),
        (httpx.ConnectError, "LLM_UNAVAILABLE"),
    ],
)
def test_transport_error(error, code):
    def handler(req):
        raise error("private")

    with pytest.raises(LLMError) as exc:
        run(handler)
    assert exc.value.code == code


def test_deadline():
    async def handler(req):
        await asyncio.Event().wait()

    with pytest.raises(LLMError) as exc:
        run(handler, settings=SETTINGS.model_copy(update={"timeout_seconds": 0.01}))
    assert exc.value.code == LLMErrorCode.TIMEOUT


def test_cancel():
    async def handler(req):
        raise asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        run(handler)


def test_invalid_or_oversized_body():
    for content in (b"{", b" " * (2 * 1024 * 1024 + 1)):
        with pytest.raises(LLMError) as exc:
            run(lambda req, raw=content: httpx.Response(200, content=raw))
        assert exc.value.code == LLMErrorCode.INVALID_RESPONSE


def test_transport_closed_after_error():
    class Transport(httpx.MockTransport):
        closed = False

        async def aclose(self):
            self.closed = True

    async def invoke():
        transport = Transport(lambda req: httpx.Response(401))
        with pytest.raises(LLMError):
            async with ChatCompletionsClient(SETTINGS, transport=transport) as client:
                await client.generate(REQUEST)
        assert transport.closed

    asyncio.run(invoke())
