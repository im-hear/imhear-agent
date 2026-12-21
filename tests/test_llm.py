"""Model boundary tests using only synthetic messages."""

import asyncio
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from imhear_agent.clients.llm import (
    LLMError,
    LLMErrorCode,
    LLMRequest,
    LLMResponse,
    Message,
    ToolCall,
    ToolDefinition,
)
from imhear_agent.clients.mock import MockLLMClient
from imhear_agent.schemas import AgentContext
from imhear_agent.schemas.common import Contract
from imhear_agent.workflows.agent import MarketAgent

SYSTEM = Message(role="system", content="근거만 요약하세요.")
USER = Message(role="user", content="예시 문서 요약")
REQUEST = LLMRequest(messages=(SYSTEM, USER), model="fixture")
TOOL = ToolDefinition(name="lookup", description="문서 조회", parameters={"type": "object"})
CALL = ToolCall(id="a", name="lookup", arguments={"keyword": "예시"})
ASK = Message(role="assistant", tool_calls=(CALL,))
RESULT = Message(role="tool", tool_call_id="a", content='{"title":"예시"}')


class Summary(Contract):
    count: int


def reply(content):
    return {
        "model": "fixture",
        "message": {"role": "assistant", "content": content},
        "usage": {"inputTokens": 12, "outputTokens": 3},
        "latencyMs": 0,
    }


def test_text_and_structured_responses():
    client = MockLLMClient(reply("  예시  "), reply('{"count":1}'))
    text = asyncio.run(client.generate(REQUEST))
    assert text.message.content == "  예시  "
    assert LLMResponse.model_validate_json(text.model_dump_json()) == text
    result = asyncio.run(client.generate_structured(REQUEST, schema=Summary))
    assert result.result == Summary(count=1)
    assert result.model == "fixture" and result.latency_ms == 0
    assert result.usage.input_tokens == 12 and result.usage.output_tokens == 3
    assert client.calls[0].request.messages == (SYSTEM, USER)
    assert client.calls[0].output_schema is None
    assert client.calls[1].output_schema == Summary.model_json_schema()
    assert USER.content not in repr(client.calls)


@pytest.mark.parametrize("content", [None, "", "  자료를 확인할게요.  "])
def test_tool_round_trip_and_call_history(content):
    message = {"role": "assistant", "content": content, "toolCalls": [CALL.model_dump()]}
    client = MockLLMClient({"model": "fixture", "message": message}, reply("완료"))
    first = LLMRequest(messages=(USER,), tools=(TOOL,))
    call = asyncio.run(client.generate(first))
    assert call.message.content == content
    assert call.message.tool_calls == (CALL,)
    second = LLMRequest(messages=(USER, call.message, RESULT))
    assert asyncio.run(client.generate(second)).message.content == "완료"
    assert client.calls[1].request.messages[1] == call.message
    assert client.calls[1].request.messages[-1].tool_call_id == CALL.id
    assert len(client.calls) == 2
    with pytest.raises(AssertionError, match="no mock replies"):
        asyncio.run(client.generate(second))


@pytest.mark.parametrize(
    "messages",
    [
        (),
        (USER, SYSTEM),
        (USER, RESULT),
        (USER, ASK),
        (USER, ASK, USER),
        (USER, ASK, RESULT, RESULT),
        (USER, ASK, RESULT, ASK, RESULT),
        (USER, ASK, RESULT.model_copy(update={"tool_call_id": "other"})),
    ],
)
def test_message_order_and_ids(messages):
    with pytest.raises(ValidationError):
        LLMRequest(messages=messages)


@pytest.mark.parametrize(
    "raw",
    [
        "not-json",
        reply(" "),
        {**reply("ok"), "latencyMs": -1},
        {**reply("ok"), "usage": {"inputTokens": True, "outputTokens": 2}},
        {"model": "fixture", "message": USER},
        {"model": "fixture", "message": ASK},
        {"model": "fixture", "message": {"role": "assistant", "toolCalls": [CALL, CALL]}},
        {"model": "fixture", "message": {"role": "assistant", "content": "x", "toolCalls": [CALL]}},
    ],
)
def test_invalid_envelopes_and_unoffered_tools(raw):
    client = MockLLMClient(raw)
    with pytest.raises(LLMError) as exc:
        asyncio.run(client.generate(REQUEST))
    assert exc.value.code == "INVALID_LLM_RESPONSE"
    assert not exc.value.retryable


@pytest.mark.parametrize(
    "content", ["private input", "{}", '{"count":"1"}', '{"count":1,"extra":2}']
)
def test_structured_output_rejects_invalid_json_or_shape(content):
    client = MockLLMClient(reply(content))
    with pytest.raises(LLMError) as exc:
        asyncio.run(client.generate_structured(REQUEST, schema=Summary))
    assert exc.value.code == "INVALID_LLM_RESPONSE"
    assert content not in str(exc.value)


def test_reused_id_in_response():
    client = MockLLMClient(LLMResponse(model="fixture", message=ASK))
    request = LLMRequest(messages=(USER, ASK, RESULT), tools=(TOOL,))
    with pytest.raises(LLMError, match="INVALID_LLM_RESPONSE"):
        asyncio.run(client.generate(request))


def test_invalid_request_does_not_consume_reply():
    client = MockLLMClient(reply("ok"))
    with pytest.raises(ValidationError):
        asyncio.run(client.generate(REQUEST.model_copy(update={"tools": (TOOL, TOOL)})))
    assert not client.calls
    assert asyncio.run(client.generate(REQUEST)).message.content == "ok"


@pytest.mark.parametrize(
    ("error", "code", "retryable"),
    [
        (TimeoutError("private input"), "LLM_TIMEOUT", True),
        (LLMError(LLMErrorCode.UNAVAILABLE), "LLM_UNAVAILABLE", True),
        (LLMError(LLMErrorCode.FAILED), "LLM_FAILED", False),
    ],
)
def test_failure_classification_without_automatic_retry(error, code, retryable):
    client = MockLLMClient(error, reply("ok"))
    with pytest.raises(LLMError) as exc:
        asyncio.run(client.generate(REQUEST))
    assert str(exc.value) == code
    assert exc.value.retryable is retryable
    assert len(client.calls) == 1
    assert asyncio.run(client.generate(REQUEST)).message.content == "ok"


def test_agent_does_not_retry_whole_workflow_on_model_timeout():
    class Example(MarketAgent):
        async def _run(self, request):
            await self.llm.generate(REQUEST)
            raise AssertionError("timeout expected")

    client = MockLLMClient(TimeoutError("private input"))
    agent = Example(llm=client, tools=AsyncMock(role=Example.role, run_id="run"))
    context = AgentContext(
        run_id="run",
        context_version="v1",
        symbol="005930",
        intent="MARKET",
        request={"query": "예시"},
        cutoff_at="2026-12-10T10:00:00Z",
    )
    response = asyncio.run(agent.run(context))
    assert response.status == "FAILED"
    assert response.error.code == "LLM_TIMEOUT" and not response.error.retryable
    assert "private input" not in response.model_dump_json()
    assert len(client.calls) == 1


def test_arguments_preserve_content_and_history_is_isolated():
    call = ToolCall(id="x", name="lookup", arguments={"term": "  keyword  "})
    assert call.arguments["term"] == "  keyword  "
    request = LLMRequest(
        messages=(
            USER,
            Message(role="assistant", tool_calls=(call,)),
            Message(role="tool", tool_call_id="x", content="ok"),
        )
    )
    client = MockLLMClient(reply("ok"))
    asyncio.run(client.generate(request))
    request.messages[1].tool_calls[0].arguments["term"] = "changed"
    assert client.calls[0].request.messages[1].tool_calls[0].arguments["term"] == "  keyword  "


@pytest.mark.parametrize("content", [None, '{"count":1}'])
def test_structured_mode_rejects_calls_even_for_advertised_tool(content):
    client = MockLLMClient(
        {
            "model": "fixture",
            "message": {"role": "assistant", "content": content, "toolCalls": [CALL]},
        }
    )
    with pytest.raises(LLMError, match="INVALID_LLM_RESPONSE"):
        asyncio.run(
            client.generate_structured(LLMRequest(messages=(USER,), tools=(TOOL,)), schema=Summary)
        )
