import asyncio

import httpx
import pytest

from imhear_agent.clients.market import (
    InvalidChart,
    InvalidMarketQuery,
    MarketSettings,
    SpringMarketClient,
)

QUERY = dict(symbol="005930", interval="DAY", start="2026-12-01", end="2026-12-08")
BAR = dict(
    startDate="2026-12-07",
    endDate="2026-12-07",
    open="69000",
    high="71000",
    low="68000",
    close="70000",
    volume=123,
    observedDays=1,
    partial=False,
    inProgress=False,
    status="provisional",
    fetchedAt="2026-12-07T08:00:00Z",
)
CHART = dict(
    **QUERY,
    schemaVersion=1,
    dataset="live-kiwoom-paper",
    currency="KRW",
    adjusted=False,
    source="kiwoom-rest-daily",
    coverage="unknown",
    bars=[BAR],
)


def fetch(response, **changes):
    def respond(request):
        if response is None:
            pytest.fail("Invalid query reached Spring")
        assert request.method == "GET"
        assert request.url.path == "/api/v1/charts/005930"
        assert dict(request.url.params) == {
            key: value for key, value in (QUERY | changes).items() if key != "symbol"
        }
        return httpx.Response(200, json=response)

    async def run():
        async with SpringMarketClient(
            MarketSettings(base_url="https://example.invalid"),
            transport=httpx.MockTransport(respond),
        ) as client:
            return await client.get_chart(**(QUERY | changes))

    return asyncio.run(run())


@pytest.mark.parametrize(
    ("interval", "start", "end", "partial"),
    [
        ("DAY", "2026-12-07", "2026-12-07", False),
        ("WEEK", "2026-12-07", "2026-12-08", True),
        ("MONTH", "2026-12-01", "2026-12-08", True),
    ],
)
def test_chart_round_trip(interval, start, end, partial):
    bar = BAR | dict(startDate=start, endDate=end, partial=partial)
    wire = CHART | dict(interval=interval, bars=[bar])
    assert fetch(wire, interval=interval).model_dump(mode="json") == wire


@pytest.mark.parametrize(
    "changes",
    [
        dict(symbol="../123"),
        dict(interval="day"),
        dict(start="2026-02-29"),
        dict(start="2026-12-09"),
        dict(start="2010-01-01"),
        dict(end="2026-12-08 "),
    ],
)
def test_invalid_request(changes):
    with pytest.raises(InvalidMarketQuery):
        fetch(None, **changes)


@pytest.mark.parametrize(
    "changes",
    [
        dict(symbol="000660"),
        dict(interval="WEEK", bars=[]),
        dict(end="2026-12-09"),
        dict(dataset="replay-test"),
        dict(source="kis-ticks"),
        dict(adjusted=True),
        dict(schemaVersion=True),
        dict(bars=[BAR, BAR]),
        dict(
            bars=[
                BAR
                | dict(
                    startDate="2026-12-09", endDate="2026-12-09", fetchedAt="2026-12-09T00:00:00Z"
                )
            ]
        ),
    ],
)
def test_invalid_chart(changes):
    with pytest.raises(InvalidChart):
        fetch(CHART | changes)


@pytest.mark.parametrize(
    "changes",
    [
        dict(close="0"),
        dict(low="70000"),
        dict(high="69999"),
        dict(open=69000),
        dict(volume=-1),
        dict(volume=True),
        dict(observedDays=2),
        dict(partial=True),
        dict(fetchedAt="2026-12-06T00:00:00Z"),
        dict(fetchedAt="2026-12-07T08:00:00"),
    ],
)
def test_invalid_bar(changes):
    with pytest.raises(InvalidChart):
        fetch(CHART | dict(bars=[BAR | changes]))
