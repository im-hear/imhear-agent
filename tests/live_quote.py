"""Opt-in checks. The second case uses one paid model call with a synthetic prompt."""

import asyncio
import os
from datetime import UTC, datetime

import pytest

from imhear_agent.clients.llm import LLMRequest, Message
from imhear_agent.clients.market import MarketSettings, SpringMarketClient
from imhear_agent.clients.provider import ChatCompletionsClient
from imhear_agent.clients.settings import LLMSettings
from imhear_agent.schemas import AgentContext
from imhear_agent.tools.chart import ChartOutput
from imhear_agent.tools.quote import QuoteOutput, market_executor

pytestmark = pytest.mark.skipif(
    not os.getenv("SPRING_MARKET_BASE_URL"), reason="Set SPRING_MARKET_BASE_URL explicitly"
)


def scope():
    return AgentContext(
        run_id="quote-smoke",
        context_version="v1",
        symbol="005930",
        intent="MARKET",
        cutoff_at=datetime.now(UTC),
        request={"query": "get_quote 도구를 symbol=005930으로 한 번 호출하세요."},
    )


def test_spring_quote():
    async def run():
        async with SpringMarketClient(MarketSettings.from_env()) as client:
            ctx = scope()
            tools = market_executor(client, ctx, allow_sample=True)
            result = await tools.run({"name": "get_quote", "arguments": {"symbol": ctx.symbol}})
            assert result.status == "SUCCESS"
            snapshot = QuoteOutput.model_validate(result.result).quote
            assert snapshot.symbol == ctx.symbol
            print("Spring", snapshot.status)

    asyncio.run(run())


@pytest.mark.skipif(
    os.getenv("RUN_QUOTE_LLM") != "1" or not os.getenv("LLM_API_KEY"),
    reason="Set RUN_QUOTE_LLM=1 and configure LLM_API_KEY for a model call",
)
def test_live_call_to_spring():
    async def run():
        async with (
            ChatCompletionsClient(LLMSettings.from_env()) as llm,
            SpringMarketClient(MarketSettings.from_env()) as client,
        ):
            ctx = scope()
            tools = market_executor(client, ctx, allow_sample=True)
            reply = await llm.generate(
                LLMRequest(
                    messages=(Message(role="user", content=ctx.request.query),),
                    tools=tools.registry.definitions(tools.role),
                )
            )
            (call,) = reply.message.tool_calls
            assert call.name == "get_quote" and call.arguments == {"symbol": ctx.symbol}
            result = await tools.execute(name=call.name, arguments=call.arguments)
            snapshot = QuoteOutput.model_validate(result).quote
            assert snapshot.symbol == ctx.symbol
            print("Model", reply.model, reply.usage, reply.latency_ms, "Spring", snapshot.status)

    asyncio.run(run())


@pytest.mark.parametrize("interval", ["DAY", "WEEK", "MONTH"])
def test_spring_chart(interval):
    if not os.getenv("SPRING_CHART_START") or not os.getenv("SPRING_CHART_END"):
        pytest.skip("Set SPRING_CHART_START and SPRING_CHART_END to a populated range")

    async def run():
        async with SpringMarketClient(MarketSettings.from_env()) as client:
            ctx = scope()
            tools = market_executor(client, ctx)
            result = await tools.execute(
                name="get_chart",
                arguments=dict(
                    symbol=ctx.symbol,
                    interval=interval,
                    start=os.environ["SPRING_CHART_START"],
                    end=os.environ["SPRING_CHART_END"],
                ),
            )
            chart = ChartOutput.model_validate(result).chart
            assert chart.bars and chart.interval == interval
            print("Spring", interval, len(chart.bars))

    asyncio.run(run())
