"""Measure the quote harness and HTTP conversion without network or model costs."""

import asyncio
from datetime import UTC, datetime
from statistics import median
from time import perf_counter_ns

import httpx

from imhear_agent.clients.market import MarketSettings, SpringMarketClient
from imhear_agent.schemas import AgentContext
from imhear_agent.tools.quote import market_executor


async def main():
    calls = 0
    snapshot = {
        "schemaVersion": 1,
        "eventId": "a" * 64,
        "dataset": "replay-benchmark",
        "symbol": "005930",
        "price": "75000",
        "source": "kis-ticks",
        "currency": "KRW",
        "sample": True,
        "status": "sample",
        "asOf": "2026-12-10T01:59:00Z",
        "receivedAt": "2026-12-10T01:59:01Z",
    }

    async def respond(request):
        nonlocal calls
        calls += 1
        await asyncio.sleep(0)
        return httpx.Response(200, json=snapshot)

    context = AgentContext(
        run_id="benchmark",
        context_version="v1",
        symbol="005930",
        intent="MARKET",
        cutoff_at=datetime(2026, 12, 10, 2, tzinfo=UTC),
        request={"query": "합성 자료 확인"},
    )
    settings = MarketSettings(base_url="https://example.invalid")
    async with SpringMarketClient(settings, transport=httpx.MockTransport(respond)) as client:
        tools = market_executor(client, context, allow_sample=True)
        for run in range(3):
            calls = 0
            times = []
            for index in range(1100):
                start = perf_counter_ns()
                result = await tools.execute(name="get_quote", arguments={"symbol": context.symbol})
                elapsed = (perf_counter_ns() - start) / 1000
                quote = result["quote"]
                if (
                    quote["price"] != snapshot["price"]
                    or quote["status"] != "sample"
                    or quote["quoteSnapshotId"] != snapshot["eventId"]
                    or calls != index + 1
                ):
                    raise RuntimeError("Unexpected quote or duplicated request")
                if index >= 100:
                    times.append(elapsed)
            print(run + 1, "p50/p95 us", f"{median(times):.1f}/{sorted(times)[949]:.1f}")


if __name__ == "__main__":
    asyncio.run(main())
