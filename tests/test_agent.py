"""Exercise the public async boundary with local implementations only."""

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from imhear_agent.clients.llm import LLMRequest, LLMResponse, Message
from imhear_agent.clients.mock import MockLLMClient
from imhear_agent.schemas import (
    AgentContext,
    Decision,
    DecisionRequest,
    DecisionResponse,
    MarketResponse,
    NewsResponse,
    TradingRequest,
    TradingResponse,
)
from imhear_agent.tools.contracts import Tool, ToolPayload
from imhear_agent.tools.executor import ScopedToolExecutor
from imhear_agent.tools.registry import ToolRegistry
from imhear_agent.workflows.agent import (
    AgentExecutionError,
    DecisionAgent,
    MarketAgent,
    NewsAgent,
    TradingAgent,
    merge_analyses,
)

EXAMPLES = Path(__file__).resolve().parents[1] / "docs" / "examples"


@pytest.fixture
def request_data():
    return DecisionRequest.model_validate_json((EXAMPLES / "agent-handoff.json").read_bytes())


@pytest.fixture
def results():
    return json.loads((EXAMPLES / "agent-results.json").read_text())


class ExampleMarket(MarketAgent):
    async def _run(self, request: AgentContext) -> MarketResponse:
        data = await self.tools.execute(name="fixture", arguments={"symbol": request.symbol})
        reply = await self.llm.generate(
            LLMRequest(messages=(Message(role="user", content="예시 자료를 요약하세요."),))
        )
        text = reply.message.content
        response = MarketResponse.model_validate(data)
        assert response.result
        result = response.result.model_copy(update={"interpretation": text})
        return response.model_copy(update={"result": result})


class ExampleNews(NewsAgent):
    async def _run(self, request: AgentContext) -> NewsResponse:
        data = await self.tools.execute(name="documents", arguments={"symbol": request.symbol})
        return NewsResponse.model_validate(data)


class ExampleDecision(DecisionAgent):
    async def _run(self, request: DecisionRequest) -> DecisionResponse:
        reply = await self.llm.generate_structured(
            LLMRequest(messages=(Message(role="user", content="예시 판단"),)),
            schema=Decision,
        )
        ctx = request.context
        return DecisionResponse(
            run_id=ctx.run_id,
            context_version=ctx.context_version,
            symbol=ctx.symbol,
            status="SUCCESS",
            result=reply.result,
        )


class ExampleTrading(TradingAgent):
    async def _run(self, request: TradingRequest) -> TradingResponse:
        ctx = request.context
        return TradingResponse(
            run_id=ctx.run_id,
            context_version=ctx.context_version,
            symbol=ctx.symbol,
            status="NEEDS_INPUT",
            message="몇 주를 원하시나요?",
        )


@pytest.fixture
def market(request_data):
    llm = AsyncMock()
    llm.generate.return_value = LLMResponse(
        model="fixture", message=Message(role="assistant", content="테스트 결과")
    )
    tools = AsyncMock(role=ExampleMarket.role, run_id=request_data.context.run_id)
    tools.execute.return_value = request_data.market.model_dump()
    return ExampleMarket(llm=llm, tools=tools)


def test_parallel_join_and_decision(request_data, market, results):
    ctx = request_data.context.model_copy(
        update={
            "intent": "DECISION",
            "quote": request_data.context.quote.model_copy(update={"status": "fresh"}),
        }
    )
    results["decision"]["cutoffAt"] = ctx.cutoff_at
    original = request_data.model_dump_json()
    news = ExampleNews(llm=AsyncMock(), tools=AsyncMock(role=ExampleNews.role, run_id=ctx.run_id))
    news.tools.execute.return_value = request_data.news.model_dump()
    llm = MockLLMClient(
        {
            "model": "fixture",
            "message": {"role": "assistant", "content": json.dumps(results["decision"]["result"])},
        }
    )
    decision = ExampleDecision(
        llm=llm, tools=AsyncMock(role=ExampleDecision.role, run_id=ctx.run_id)
    )

    async def run():
        m, n = await asyncio.gather(market.run(ctx), news.run(ctx))
        joined = merge_analyses(ctx, news=n, market=m)
        assert joined.market.result.interpretation == "테스트 결과"
        assert joined.news == request_data.news
        return await decision.run(joined)

    assert asyncio.run(run()) == DecisionResponse.model_validate(results["decision"])
    assert request_data.model_dump_json() == original
    market.tools.execute.assert_awaited_once_with(name="fixture", arguments={"symbol": "005930"})
    market.llm.generate.assert_awaited_once()
    assert [a.role.value for a in (market, news, decision, ExampleTrading)] == [
        "market",
        "news",
        "decision",
        "trading",
    ]


def test_needs_input_without_side_effects(results):
    request = TradingRequest.model_validate(results["tradingRequest"])
    tools = AsyncMock(role=ExampleTrading.role, run_id=request.context.run_id)
    agent = ExampleTrading(llm=AsyncMock(), tools=tools)
    received = asyncio.run(agent.run(request))
    assert received == TradingResponse.model_validate(results["tradingResponse"])
    assert not agent.tools.mock_calls and not agent.llm.mock_calls


def test_revalidate_nested_input_before_dependencies(request_data, market):
    ctx = request_data.context
    invalid = ctx.model_copy(update={"quote": ctx.quote.model_copy(update={"price": "-1"})})
    with pytest.raises(ValidationError):
        asyncio.run(market.run(invalid))
    assert not market.tools.mock_calls and not market.llm.mock_calls


@pytest.mark.parametrize(
    "change",
    [{"runId": "other"}, {"contextVersion": "other"}, {"symbol": "000660"}, {"status": "BAD"}],
)
def test_bad_output_does_not_replace_scope(market, request_data, change):
    market.tools.execute.return_value.update(change)
    response = asyncio.run(market.run(request_data.context))
    assert response.status == "FAILED"
    assert response.error.code == "INVALID_AGENT_OUTPUT"
    assert response.result is None
    request_data.context.check_scope(response)


def test_model_copy_cannot_bypass_validation(market, request_data):
    reply = market.llm.generate.return_value
    invalid = reply.message.model_copy(update={"content": "   "})
    market.llm.generate.return_value = reply.model_copy(update={"message": invalid})
    response = asyncio.run(market.run(request_data.context))
    assert response.error.code == "INVALID_AGENT_OUTPUT"


def test_reject_price_mismatch_before_join(market, request_data):
    market.tools.execute.return_value["result"]["facts"][0]["value"] = "1"
    response = asyncio.run(market.run(request_data.context))
    assert response.error.code == "INVALID_AGENT_OUTPUT"


@pytest.mark.parametrize(
    ("error", "code"),
    [(TimeoutError, "UPSTREAM_TIMEOUT"), (AgentExecutionError, "AGENT_EXECUTION_FAILED")],
)
def test_failure_preserved_on_merge(market, request_data, error, code):
    market.tools.execute.side_effect = error("private provider message")
    failed = asyncio.run(market.run(request_data.context))
    joined = merge_analyses(request_data.context, market=failed, news=request_data.news)
    assert joined.news.status == "SUCCESS"
    assert joined.market.status == "FAILED"
    assert joined.market.error.code == code
    assert joined.market.error.retryable is False
    assert "private" not in failed.model_dump_json()
    market.tools.execute.assert_awaited_once()
    market.llm.generate.assert_not_awaited()


@pytest.mark.parametrize("error", [asyncio.CancelledError, RuntimeError])
def test_cancellation_and_unexpected_bugs_propagate(market, request_data, error):
    market.tools.execute.side_effect = error()
    with pytest.raises(error):
        asyncio.run(market.run(request_data.context))


def test_join_rejects_unrelated_result_and_wrong_role(request_data):
    ctx = request_data.context
    other = request_data.market.model_copy(update={"run_id": "other"})
    with pytest.raises(ValidationError):
        merge_analyses(ctx, market=other, news=request_data.news)
    with pytest.raises(TypeError):
        merge_analyses(ctx, market=request_data.news, news=request_data.news)


def test_wrong_role_without_result_is_not_coerced(market, request_data):
    stopped = request_data.news.model_copy(update={"status": "STOPPED", "result": None})
    market._run = AsyncMock(return_value=stopped)
    response = asyncio.run(market.run(request_data.context))
    assert response.error.code == "INVALID_AGENT_OUTPUT"


@pytest.mark.parametrize(
    ("role", "different_run", "status", "code"),
    [
        (TradingAgent.role, False, "BLOCKED", "TOOL_SCOPE_MISMATCH"),
        (NewsAgent.role, True, "BLOCKED", "TOOL_SCOPE_MISMATCH"),
        (NewsAgent.role, False, "BLOCKED", "TOOL_FORBIDDEN"),
        (TradingAgent.role, True, "BLOCKED", "TOOL_SCOPE_MISMATCH"),
    ],
)
def test_tool_scope_and_forbidden_call(request_data, role, different_run, status, code):
    ctx = request_data.context
    handler = AsyncMock()
    registry = ToolRegistry()
    registry.register(
        Tool(
            name="create_draft",
            description="테스트",
            input_type=ToolPayload,
            output_type=ToolPayload,
            handler=handler,
            timeout_seconds=1,
        )
    )

    class ForbiddenNews(NewsAgent):
        async def _run(self, request):
            await self.tools.execute(name="create_draft", arguments={})
            raise AssertionError("Should not reach handler")

    tools = ScopedToolExecutor(registry, role, "other" if different_run else ctx.run_id)
    response = asyncio.run(ForbiddenNews(llm=AsyncMock(), tools=tools).run(ctx))
    assert response.status == status
    assert response.error.code == code and not response.error.retryable
    handler.assert_not_awaited()
