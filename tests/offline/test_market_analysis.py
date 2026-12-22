import asyncio
import json

import httpx
import pytest

from imhear_agent.clients.llm import LLMError, LLMErrorCode
from imhear_agent.clients.market import MarketSettings, SpringMarketClient
from imhear_agent.clients.mock import MockLLMClient
from imhear_agent.workflows.agent import merge_analyses
from imhear_agent.workflows.market.analysis import analyze_market

from .chart_sample import BAR, CHART


@pytest.fixture
def context(agent_context):
    return agent_context.model_copy(update={"quote": None})


@pytest.fixture
def quote(quote_json):
    return quote_json | dict(
        dataset="live-kiwoom-paper",
        source="kiwoom-ticks",
        price="101",
        previousClose="100",
        previousCloseDate="2026-12-09",
        changeAmount="1",
        changeRate="1.00",
        direction="UP",
        previousCloseStatus="AVAILABLE",
    )


@pytest.fixture
def chart():
    return CHART | dict(
        start="2026-11-10",
        end="2026-12-09",
        bars=[
            BAR | dict(close="69000", volume=100),
            BAR
            | dict(startDate="2026-12-08", endDate="2026-12-08", fetchedAt="2026-12-08T08:00:00Z"),
        ],
    )


def model(**changes):
    data = dict(focus="PERIOD", risk="COVERAGE") | changes
    return MockLLMClient(
        dict(model="offline", message=dict(role="assistant", content=json.dumps(data)))
    )


def run(context, quote, chart, llm):
    calls = []

    def respond(request):
        name = request.url.path.split("/")[-2]
        calls.append(name)
        body = quote if name == "quotes" else chart
        return body if isinstance(body, httpx.Response) else httpx.Response(200, json=body)

    async def execute():
        async with SpringMarketClient(
            MarketSettings(base_url="https://example.invalid"),
            transport=httpx.MockTransport(respond),
        ) as client:
            return await analyze_market(context, client=client, llm=llm)

    pinned, result = asyncio.run(execute())
    assert calls == (["quotes"] if context.quote is None else []) + ["charts"]
    return pinned, result


@pytest.mark.parametrize(
    ("close", "signal", "word"),
    [("70000", "UP", "상승"), ("68000", "DOWN", "하락"), ("69000", "FLAT", "보합")],
)
def test_analysis_and_handoff(context, quote, chart, decision_request, close, signal, word):
    chart["bars"][1]["close"] = close
    llm = model(focus="DIVERGENCE" if signal == "DOWN" else "PERIOD")
    pinned, response = run(context, quote, chart, llm)
    assert response.status == "SUCCESS"
    assert context.quote is None
    assert len(llm.calls) == 1 and not llm.calls[0].request.tools
    assert context.request.query not in llm.calls[0].request.messages[-1].content
    assert f"마지막 종가는 {word}" in response.result.interpretation
    facts = {f.name: f for f in response.result.facts}
    assert facts["price"].source_ref == pinned.quote.quote_snapshot_id
    assert facts["change_rate"].value == "1.00"
    assert facts["daily_volume_change_rate"].value == "23.00"
    assert facts["last_close"].value == close
    assert merge_analyses(pinned, market=response, news=decision_request.news).market == response
    assert (
        run(pinned, None, chart, model(focus="DIVERGENCE" if signal == "DOWN" else "PERIOD"))[1]
        == response
    )


@pytest.mark.parametrize(
    "changes",
    [dict(price="100000"), dict(period="DOWN"), dict(risk="매수하세요"), dict(focus="DIVERGENCE")],
)
def test_tampered_model(context, quote, chart, changes):
    _, response = run(context, quote, chart, model(**changes))
    assert response.status == "FAILED" and response.error.code == "INVALID_LLM_RESPONSE"


@pytest.mark.parametrize("status", ["stale", "unverified"])
def test_exclude_unusable_quote(context, quote, chart, status):
    quote["status"] = status
    if status == "unverified":
        quote.update(
            asOf=None,
            previousCloseStatus="UNAVAILABLE",
            previousClose=None,
            previousCloseDate=None,
            changeAmount=None,
            changeRate=None,
            direction=None,
        )
    _, response = run(context, quote, chart, model())
    assert response.status == "PARTIAL"
    assert "price" not in {f.name for f in response.result.facts}


def test_missing(context, chart):
    missing = httpx.Response(404, json={"code": "QUOTE_NOT_FOUND"})
    _, response = run(context, missing, chart | dict(bars=[]), MockLLMClient())
    assert response.status == "INSUFFICIENT_EVIDENCE"


def test_unfinished(context, quote, chart):
    chart["bars"][0]["inProgress"] = True
    _, response = run(context, quote, chart, model(focus="DAILY"))
    assert response.status == "PARTIAL"
    assert all(f.source == "kiwoom-ticks" for f in response.result.facts)


def test_zero_volume(context, quote, chart):
    chart["bars"][0]["volume"] = 0
    _, response = run(context, quote, chart, model())
    assert response.status == "PARTIAL"
    assert all(f.name != "daily_volume_change_rate" for f in response.result.facts)


def test_tool_errors(context, quote, chart):
    _, response = run(context, quote, httpx.Response(503), model(focus="DAILY"))
    assert response.status == "PARTIAL" and response.error.code == "TOOL_FAILED"
    _, response = run(context, httpx.Response(504), chart, model())
    assert response.status == "PARTIAL" and response.error.code == "TOOL_TIMEOUT"
    _, response = run(context, httpx.Response(503), httpx.Response(503), MockLLMClient())
    assert response.status == "FAILED"
    chart["bars"][1]["fetchedAt"] = "2026-12-10T02:00:01Z"
    _, response = run(context, quote, chart, MockLLMClient())
    assert response.status == "FAILED" and response.error.code == "INVALID_TOOL_OUTPUT"


def test_llm_failure(context, quote, chart):
    _, response = run(context, quote, chart, MockLLMClient(LLMError(LLMErrorCode.TIMEOUT)))
    assert response.status == "FAILED" and response.error.code == "LLM_TIMEOUT"


def test_incomplete_quote_keeps_verified_price(context, quote, chart):
    quote.update(
        previousCloseStatus="MISSING",
        previousClose=None,
        previousCloseDate=None,
        changeAmount=None,
        changeRate=None,
        direction=None,
    )
    _, response = run(context, quote, chart, model(focus="VOLUME", risk="VOLUME"))
    assert response.status == "PARTIAL"
    assert response.result.interpretation.startswith("첫 봉")
    assert {f.name for f in response.result.facts if f.source == "kiwoom-ticks"} == {"price"}


def test_invalid_quote_stops_before_chart(context, quote):
    def respond(request):
        assert request.url.path == "/api/v1/quotes/005930"
        return httpx.Response(200, json=quote | dict(price="200"))

    async def execute():
        async with SpringMarketClient(
            MarketSettings(base_url="https://example.invalid"),
            transport=httpx.MockTransport(respond),
        ) as client:
            return await analyze_market(context, client=client, llm=MockLLMClient())

    _, response = asyncio.run(execute())
    assert response.status == "FAILED" and response.error.code == "INVALID_TOOL_OUTPUT"
