"""Measure a 90-day synthetic chart through the MARKET harness without network I/O."""

import asyncio
from datetime import UTC, date, datetime, timedelta
from statistics import median
from time import perf_counter_ns

import httpx

from imhear_agent.clients.market import MarketSettings, SpringMarketClient
from imhear_agent.schemas import AgentContext
from imhear_agent.tools.quote import market_executor


async def main():
    start = date(2026, 1, 1)
    end = start + timedelta(days=89)
    query = dict(symbol="005930", interval="DAY", start=start.isoformat(), end=end.isoformat())
    bars = []
    for offset in range(90):
        day = start + timedelta(days=offset)
        if day.weekday() < 5:
            bars.append(
                dict(
                    startDate=day.isoformat(),
                    endDate=day.isoformat(),
                    open="69000",
                    high="71000",
                    low="68000",
                    close="70000",
                    volume=123,
                    observedDays=1,
                    partial=False,
                    inProgress=False,
                    status="provisional",
                    fetchedAt=f"{day}T08:00:00Z",
                )
            )
    chart = dict(
        **query,
        schemaVersion=1,
        dataset="live-kiwoom-paper",
        currency="KRW",
        adjusted=False,
        source="kiwoom-rest-daily",
        coverage="unknown",
        bars=bars,
    )
    calls = 0

    def respond(request):
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=chart)

    context = AgentContext(
        run_id="benchmark",
        context_version="v1",
        symbol=query["symbol"],
        intent="MARKET",
        cutoff_at=datetime(2026, 4, 1, tzinfo=UTC),
        request={"query": "합성 자료 확인"},
    )
    settings = MarketSettings(base_url="https://example.invalid")
    async with SpringMarketClient(settings, transport=httpx.MockTransport(respond)) as client:
        tools = market_executor(client, context)
        for run in range(3):
            times = []
            calls = 0
            for index in range(1100):
                before = perf_counter_ns()
                result = await tools.execute(name="get_chart", arguments=query)
                elapsed = (perf_counter_ns() - before) / 1000
                if result["chart"] != chart or calls != index + 1:
                    raise RuntimeError("Unexpected chart or duplicated request")
                if index >= 100:
                    times.append(elapsed)
            print(
                run + 1,
                len(bars),
                "bars p50/p95 us",
                f"{median(times):.1f}/{sorted(times)[949]:.1f}",
            )


if __name__ == "__main__":
    asyncio.run(main())
