import asyncio
import logging

import httpx
import pytest

from imhear_agent.clients.market import (
    InvalidChart,
    InvalidMarketQuery,
    MarketSettings,
    SpringMarketClient,
)
from imhear_agent.schemas.common import AgentRole
from imhear_agent.tools.executor import ScopedToolExecutor
from imhear_agent.tools.quote import market_executor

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


@pytest.fixture
def context(agent_context):
    return agent_context.model_copy(update={"quote": None})


def invoke(ctx, response=None, *, role=AgentRole.MARKET, args=QUERY):
    def respond(request):
        if response is None:
            pytest.fail("Forbidden request reached Spring")
        if isinstance(response, Exception):
            raise response
        return response

    async def run():
        async with SpringMarketClient(
            MarketSettings(base_url="https://example.invalid"),
            transport=httpx.MockTransport(respond),
        ) as client:
            registry = market_executor(client, ctx).registry
            specs = {item.name: item.parameters for item in registry.definitions(role)}
            if role == AgentRole.MARKET:
                assert set(specs["get_chart"]["required"]) == set(QUERY)
            else:
                assert "get_chart" not in specs
            return await ScopedToolExecutor(registry, role, ctx.run_id).run(
                {"name": "get_chart", "arguments": args}
            )

    return asyncio.run(run())


@pytest.mark.parametrize("role", [AgentRole.NEWS, AgentRole.DECISION, AgentRole.TRADING])
def test_market_only(context, role):
    assert invoke(context, role=role).status == "BLOCKED"


@pytest.mark.parametrize(
    "changes",
    [
        dict(symbol="000660"),
        dict(end="2026-12-11"),
        dict(url="http://other.invalid"),
        dict(interval="MINUTE"),
        dict(start="2026-12-09"),
    ],
)
def test_scope_before_http(context, changes):
    assert invoke(context, args=QUERY | changes).error.code == "INVALID_TOOL_INPUT"


def test_partial_bar_preserved(context, caplog):
    caplog.set_level(logging.INFO)
    args = QUERY | dict(interval="WEEK", end="2026-12-10")
    bar = BAR | dict(
        endDate=args["end"], partial=True, inProgress=True, fetchedAt="2026-12-10T02:00:00Z"
    )
    chart = CHART | args | dict(bars=[bar])
    assert invoke(context, httpx.Response(200, json=chart), args=args).result == {"chart": chart}
    assert "005930" not in caplog.text and "2026-12-01" not in caplog.text


def test_empty_chart(context):
    assert invoke(context, httpx.Response(200, json=CHART | dict(bars=[]))).status == "NO_DATA"


def test_dataset_mismatch(agent_context):
    assert (
        invoke(agent_context, httpx.Response(200, json=CHART)).error.code == "INVALID_TOOL_OUTPUT"
    )


@pytest.mark.parametrize(
    ("response", "code"),
    [
        (httpx.Response(400), "INVALID_TOOL_INPUT"),
        (httpx.Response(404), "TOOL_FAILED"),
        (httpx.Response(503), "TOOL_FAILED"),
        (httpx.Response(504), "TOOL_TIMEOUT"),
        (httpx.ReadTimeout("timeout"), "TOOL_TIMEOUT"),
        (httpx.ConnectError("down"), "TOOL_FAILED"),
        (httpx.Response(200, content=b"bad"), "INVALID_TOOL_OUTPUT"),
        (
            httpx.Response(
                200, json=CHART | dict(bars=[BAR | dict(fetchedAt="2026-12-10T02:00:01Z")])
            ),
            "INVALID_TOOL_OUTPUT",
        ),
    ],
)
def test_chart_failures(context, response, code):
    assert invoke(context, response).error.code == code
