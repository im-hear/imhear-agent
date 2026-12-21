import asyncio
import json
import logging

import httpx
import pytest

from imhear_agent.clients.llm import LLMRequest, Message, ToolCall
from imhear_agent.clients.market import MarketSettings, SpringMarketClient
from imhear_agent.clients.mock import MockLLMClient
from imhear_agent.schemas import AgentContext
from imhear_agent.schemas.common import AgentRole
from imhear_agent.tools.executor import ScopedToolExecutor
from imhear_agent.tools.quote import QuoteOutput, market_executor
from imhear_agent.workflows.agent import MarketAgent

CALL = ToolCall(id="q1", name="get_quote", arguments={"symbol": "005930"})
SETTINGS = MarketSettings(base_url="https://example.invalid")


@pytest.fixture
def context(agent_context):
    return agent_context.model_copy(update={"quote": None})


def execute(ctx, response, *, role=AgentRole.MARKET, args=None, sample=False):
    async def run():
        def respond(req):
            if response is None:
                pytest.fail("Unauthorized HTTP request")
            return response

        async with SpringMarketClient(SETTINGS, transport=httpx.MockTransport(respond)) as client:
            market = market_executor(client, ctx, allow_sample=sample)
            tools = ScopedToolExecutor(market.registry, role, ctx.run_id)
            return await tools.run(
                {"name": "get_quote", "arguments": CALL.arguments if args is None else args}
            )

    return asyncio.run(run())


def test_llm_quote_roundtrip(context, quote_json, caplog):
    caplog.set_level(logging.INFO)
    llm = MockLLMClient(
        {"model": "offline", "message": {"role": "assistant", "toolCalls": [CALL]}},
        {"model": "offline", "message": {"role": "assistant", "content": "확인했습니다."}},
    )
    calls = []

    def respond(req):
        calls.append(req.url.path)
        return httpx.Response(200, json=quote_json)

    async def run():
        async with SpringMarketClient(SETTINGS, transport=httpx.MockTransport(respond)) as client:
            tools = market_executor(client, context)
            specs = tools.registry.definitions(tools.role)
            assert specs[0].parameters["required"] == ["symbol"]
            messages = (Message(role="user", content="005930 시세 조회"),)
            ask = (await llm.generate(LLMRequest(messages=messages, tools=specs))).message
            (call,) = ask.tool_calls
            data = await tools.execute(name=call.name, arguments=call.arguments)
            quote = QuoteOutput.model_validate(data).quote
            frozen = AgentContext.model_validate(context.model_copy(update={"quote": quote}))
            assert frozen.quote.price == quote_json["price"] and context.quote is None
            result = Message(role="tool", tool_call_id=call.id, content=json.dumps(data))
            await llm.generate(LLMRequest(messages=(*messages, ask, result)))
            assert json.loads(llm.calls[1].request.messages[-1].content) == data

    asyncio.run(run())
    assert calls == ["/api/v1/quotes/005930"]
    assert "tool=get_quote" in caplog.text and context.run_id in caplog.text
    assert "005930" not in caplog.text and quote_json["price"] not in caplog.text


@pytest.mark.parametrize("role", [AgentRole.TRADING, AgentRole.NEWS, AgentRole.DECISION])
def test_denied(context, role):
    assert execute(context, None, role=role).status == "BLOCKED"


@pytest.mark.parametrize(
    "args", [{}, {"symbol": "000001"}, {"symbol": "005930", "url": "https://other.invalid"}]
)
def test_argument_scope(context, args):
    assert execute(context, None, args=args).error.code == "INVALID_TOOL_INPUT"


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (400, "INVALID_TOOL_INPUT"),
        (503, "TOOL_FAILED"),
        (504, "TOOL_TIMEOUT"),
        (200, "INVALID_TOOL_OUTPUT"),
    ],
)
def test_failure(context, status, code):
    response = execute(context, httpx.Response(status, json={"code": "MARKET_UNAVAILABLE"}))
    assert response.status == "FAILED" and response.error.code == code
    assert response.result is None


def test_no_data_handoff(context):
    class EmptyMarket(MarketAgent):
        async def _run(self, request):
            await self.tools.execute(name=CALL.name, arguments=CALL.arguments)
            raise AssertionError("Unexpected quote")

    def respond(req):
        return httpx.Response(404, json={"code": "QUOTE_NOT_FOUND"})

    async def run():
        async with SpringMarketClient(SETTINGS, transport=httpx.MockTransport(respond)) as client:
            tools = market_executor(client, context)
            agent = EmptyMarket(llm=MockLLMClient(), tools=tools)
            reply = await agent.run(context)
            assert reply.status == "NO_DATA" and reply.result is reply.error is None
            assert reply.message and reply.run_id == context.run_id

    asyncio.run(run())


def test_sample_is_opt_in(context, quote_json):
    quote_json.update(dataset="replay-test", sample=True, status="sample")
    assert (
        execute(context, httpx.Response(200, json=quote_json)).error.code == "INVALID_TOOL_OUTPUT"
    )
    result = execute(context, httpx.Response(200, json=quote_json), sample=True)
    assert result.result["quote"]["status"] == "sample"


def test_frozen_quote_cannot_change(agent_context, quote_json):
    response = execute(agent_context, httpx.Response(200, json=quote_json))
    assert response.error.code == "INVALID_TOOL_OUTPUT"


@pytest.mark.parametrize("field", ["asOf", "receivedAt"])
def test_cutoff(context, quote_json, field):
    quote_json[field] = "2026-12-10T02:00:01Z"
    assert (
        execute(context, httpx.Response(200, json=quote_json)).error.code == "INVALID_TOOL_OUTPUT"
    )


@pytest.mark.parametrize("status", ["stale", "unverified"])
def test_status_is_not_upgraded(context, quote_json, status):
    quote_json["status"] = status
    if status == "unverified":
        quote_json.update(source="kis-rest-price", asOf=None, sourceEventId=None)
    quote = execute(context, httpx.Response(200, json=quote_json)).result["quote"]
    assert quote["status"] == status and quote["asOf"] == quote_json["asOf"]


def test_no_data_is_distinct_from_failure(context):
    outcome = execute(context, httpx.Response(404, json={"code": "QUOTE_NOT_FOUND"}))
    assert outcome.status == "NO_DATA" and outcome.error is outcome.result is None
    unknown = execute(context, httpx.Response(404, json={"code": "ROUTE_NOT_FOUND"}))
    assert unknown.status == "FAILED" and unknown.error.code == "TOOL_FAILED"
