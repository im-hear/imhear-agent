"""Offline latency baseline for Agent.run and merge_analyses. See docs/agent-execution.md."""

import asyncio
import json
import platform
from pathlib import Path
from statistics import median
from time import perf_counter_ns
from unittest.mock import Mock

import pydantic

from imhear_agent.clients.llm import LLMClient
from imhear_agent.schemas import AgentContext, DecisionRequest, MarketResponse, NewsResponse
from imhear_agent.workflows.agent import (
    MarketAgent,
    NewsAgent,
    ToolExecutor,
    merge_analyses,
)

EXAMPLE = Path(__file__).resolve().parents[1] / "docs/examples/agent-handoff.json"
SAMPLES = 1000
ROUNDS = 3


def fixture(count: int) -> DecisionRequest:
    data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    result = data["news"]["result"]
    claim = result["claims"][0]
    ref = claim["evidence"][0]
    result["claims"] = [
        {
            **claim,
            "evidence": [
                {**ref, "documentId": f"doc-{i}", "url": f"https://example.org/disclosure/{i}"}
            ],
        }
        for i in range(1, count + 1)
    ]
    return DecisionRequest.model_validate(data)


async def measure(data: DecisionRequest, concurrency: int) -> list[tuple[float, float, float]]:
    class FixedMarket(MarketAgent):
        async def _run(self, request: AgentContext) -> MarketResponse:
            await asyncio.sleep(0)
            return data.market

    class FixedNews(NewsAgent):
        async def _run(self, request: AgentContext) -> NewsResponse:
            await asyncio.sleep(0)
            return data.news

    llm = Mock(spec=LLMClient)
    tools = Mock(spec=ToolExecutor, role=MarketAgent.role, run_id=data.context.run_id)
    news_tools = Mock(spec=ToolExecutor, role=NewsAgent.role, run_id=data.context.run_id)
    market = FixedMarket(llm=llm, tools=tools)
    news = FixedNews(llm=llm, tools=news_tools)
    ctx = data.context

    async def one():
        start = perf_counter_ns()
        m, n = await asyncio.gather(market.run(ctx), news.run(ctx))
        split = perf_counter_ns()
        joined = merge_analyses(ctx, market=m, news=n)
        end = perf_counter_ns()
        return joined, ((split - start) / 1000, (end - split) / 1000, (end - start) / 1000)

    timings = []
    for batch in range(10 + SAMPLES // concurrency):
        results = await asyncio.gather(*(one() for _ in range(concurrency)))
        for joined, durations in results:
            if joined != data or llm.mock_calls or tools.mock_calls or news_tools.mock_calls:
                raise RuntimeError("Expected the original fixture and no external calls")
            if batch >= 10:
                timings.append(durations)
    return timings


def summary(values: tuple[float, ...]) -> str:
    # Nearest rank for p95, in microseconds.
    return f"{median(values):.1f}/{sorted(values)[len(values) * 95 // 100 - 1]:.1f}"


async def main() -> None:
    print(platform.system(), platform.machine(), platform.python_version(), pydantic.__version__)
    print("claims bytes concurrency round samples run_p50/p95 merge_p50/p95 total_p50/p95 (us)")
    for count in (1, 10):
        data = fixture(count)
        size = len(data.model_dump_json().encode())
        for concurrency in (1, 10):
            for repeat in range(1, ROUNDS + 1):
                rows = await measure(data, concurrency)
                print(
                    count,
                    size,
                    concurrency,
                    repeat,
                    len(rows),
                    *(summary(column) for column in zip(*rows, strict=True)),
                )


if __name__ == "__main__":
    asyncio.run(main())
