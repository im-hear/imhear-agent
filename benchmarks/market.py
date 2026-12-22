"""Measure one unpinned market workflow including both Tool calls and a mock LLM."""

import asyncio
from datetime import date, timedelta
from statistics import median
from time import perf_counter_ns

import httpx

from imhear_agent.clients.market import MarketSettings, SpringMarketClient
from imhear_agent.clients.mock import MockLLMClient
from imhear_agent.schemas import AgentContext
from imhear_agent.workflows.market.analysis import analyze_market


async def main():
    context = AgentContext(
        run_id="benchmark",
        context_version="v1",
        intent="MARKET",
        symbol="005930",
        cutoff_at="2026-12-10T02:00:00Z",
        request={"query": "합성 자료 확인"},
    )
    quote = dict(
        schemaVersion=1,
        dataset="live-kiwoom-paper",
        symbol=context.symbol,
        eventId="a" * 64,
        price="70000",
        currency="KRW",
        sample=False,
        status="fresh",
        source="kiwoom-ticks",
        asOf="2026-12-10T01:59:58Z",
        receivedAt="2026-12-10T01:59:59Z",
        previousCloseStatus="AVAILABLE",
        previousCloseDate="2026-12-09",
        previousClose="69000",
        changeAmount="1000",
        changeRate="1.45",
        direction="UP",
    )
    bars = []
    for index in range(30):
        day = date(2026, 11, 10) + timedelta(days=index)
        if day.weekday() < 5:
            bars.append(
                dict(
                    startDate=str(day),
                    endDate=str(day),
                    open="68000",
                    close="69000",
                    low="67000",
                    high="70000",
                    observedDays=1,
                    volume=100 + index,
                    partial=False,
                    inProgress=False,
                    status="provisional",
                    fetchedAt=f"{day}T08:00:00Z",
                )
            )
    chart = dict(
        schemaVersion=1,
        dataset=quote["dataset"],
        symbol=context.symbol,
        interval="DAY",
        start="2026-11-10",
        end="2026-12-09",
        currency="KRW",
        adjusted=False,
        source="kiwoom-rest-daily",
        coverage="unknown",
        bars=bars,
    )
    calls = []

    def respond(request):
        calls.append(request.url.path.split("/")[-2])
        return httpx.Response(200, json=quote if calls[-1] == "quotes" else chart)

    reply = dict(
        model="offline",
        message=dict(role="assistant", content='{"focus":"PERIOD","risk":"COVERAGE"}'),
    )
    async with SpringMarketClient(
        MarketSettings(base_url="https://example.invalid"), transport=httpx.MockTransport(respond)
    ) as client:
        for run in range(3):
            times = []
            for index in range(330):
                calls.clear()
                llm = MockLLMClient(reply)
                before = perf_counter_ns()
                _, response = await analyze_market(context, client=client, llm=llm)
                elapsed = (perf_counter_ns() - before) / 1e6
                if (
                    response.status != "SUCCESS"
                    or calls != ["quotes", "charts"]
                    or len(llm.calls) != 1
                ):
                    raise RuntimeError("Unexpected analysis or dependency call count")
                if index >= 30:
                    times.append(elapsed)
            print(
                run + 1,
                len(bars),
                "bars p50/p95 ms",
                f"{median(times):.2f}/{sorted(times)[284]:.2f}",
            )


if __name__ == "__main__":
    asyncio.run(main())
