"""Opt-in Spring + model integration. Uses one billable request on a populated fixture."""

import asyncio
import os
from datetime import UTC, datetime
from time import perf_counter

import pytest

from imhear_agent.clients.market import MarketSettings, SpringMarketClient
from imhear_agent.clients.provider import ChatCompletionsClient
from imhear_agent.clients.settings import LLMSettings
from imhear_agent.schemas import AgentContext
from imhear_agent.workflows.market.analysis import analyze_market


@pytest.mark.skipif(
    os.getenv("RUN_MARKET_LLM") != "1", reason="Explicitly enable a paid model call"
)
def test_spring_market_llm():
    async def run():
        context = AgentContext(
            run_id="market-smoke",
            context_version="v1",
            symbol="005930",
            cutoff_at=os.getenv("MARKET_CUTOFF") or datetime.now(UTC),
            intent="MARKET",
            request={"query": "최근 시장 흐름을 분석해 주세요."},
        )
        async with (
            SpringMarketClient(MarketSettings.from_env()) as client,
            ChatCompletionsClient(LLMSettings.from_env()) as llm,
        ):
            start = perf_counter()
            pinned, response = await analyze_market(context, client=client, llm=llm)
            print(response.status, round((perf_counter() - start) * 1000), "ms")
            assert response.status == "SUCCESS", response.error
            response.result.check_context(pinned)
            assert {"price", "period_change_rate", "daily_volume_change_rate"} <= {
                f.name for f in response.result.facts
            }

    asyncio.run(run())
