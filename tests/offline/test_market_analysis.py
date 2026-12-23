import asyncio
import json
from contextlib import asynccontextmanager

import httpx
import pytest

from imhear_agent import main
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


def test_question_http_intent_dispatches_registered_market_tools(monkeypatch, quote, chart):
    monkeypatch.setenv("AGENT_INTERNAL_TOKEN", "test-only-token")
    monkeypatch.setenv("SPRING_MARKET_BASE_URL", "https://example.invalid")
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    llm = model(focus="PRICE")
    calls = []

    def respond(request):
        assert request.method == "GET"
        resource = request.url.path.split("/")[-2]
        calls.append((resource, request.url.params.get("interval")))
        if resource == "quotes":
            return httpx.Response(200, json=quote)
        assert resource == "charts"
        return httpx.Response(200, json=chart | dict(request.url.params) | {"bars": []})

    @asynccontextmanager
    async def provider(_settings):
        yield llm

    monkeypatch.setattr(
        main,
        "SpringMarketClient",
        lambda settings: SpringMarketClient(settings, transport=httpx.MockTransport(respond)),
    )
    monkeypatch.setattr(main, "ChatCompletionsClient", provider)

    async def execute():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main.app),
            base_url="http://test",
            headers={"Agent-Token": "test-only-token"},
        ) as client:

            async def submit(query):
                response = await client.post("/internal/v1/questions", json={"query": query})
                assert response.status_code == 200
                return response.json()

            response = await submit("삼성전자 현재가")
            assert response["route"]["mode"] == "QUOTE"
            assert response["market"]["status"] == "SUCCESS"
            assert calls == [("quotes", None)]
            assert not llm.calls

            monkeypatch.setenv("LLM_API_KEY", "test-only-key")
            response = await submit("삼성전자 3개월 주가 흐름")
            assert response["route"]["mode"] == "TREND"
            assert calls == [("quotes", None), ("quotes", None), ("charts", "WEEK")]

            calls.clear()
            model_calls = len(llm.calls)
            response = await submit("삼성전자 지정가 70,000원 2주 매수")
            assert response["route"]["intent"] == "ORDER_DRAFT"
            assert response.get("run_id") is None
            assert not calls
            assert len(llm.calls) == model_calls

    asyncio.run(execute())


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


def test_period_reply(context, quote, chart):
    from imhear_agent.workflows.market.reply import Horizon, summarize

    pinned, result = run(context, quote, chart, model())
    reply = summarize(pinned, result, Horizon.RECENT)
    assert reply.as_of and reply.source_ref and "최근 30일" in reply.answer
    assert "23.00%" in reply.answer
    chart["bars"] = []
    pinned, result = run(context, quote, chart, model(focus="DAILY"))
    assert summarize(pinned, result, Horizon.RECENT).status == "INSUFFICIENT_EVIDENCE"


def test_authenticated_market_http(monkeypatch, context, quote, chart):
    from contextlib import nullcontext

    from httpx import ASGITransport, AsyncClient

    from imhear_agent import main

    monkeypatch.setenv("AGENT_INTERNAL_TOKEN", "test-only")
    monkeypatch.setenv("LLM_API_KEY", "test-only")
    monkeypatch.setenv("SPRING_MARKET_BASE_URL", "https://example.invalid")
    monkeypatch.setattr(main, "build_context", lambda *_: context)
    calls = []

    def respond(req):
        calls.append(req.url.path)
        return httpx.Response(200, json=quote if "quotes" in req.url.path else chart)

    monkeypatch.setattr(
        main,
        "SpringMarketClient",
        lambda settings: SpringMarketClient(settings, transport=httpx.MockTransport(respond)),
    )
    llm = model()
    monkeypatch.setattr(main, "ChatCompletionsClient", lambda _: nullcontext(llm))

    async def request():
        async with AsyncClient(
            transport=ASGITransport(app=main.app), base_url="https://app.invalid"
        ) as http:
            return await http.post(
                "/internal/v1/market/analysis",
                json={"symbol": "005930", "query": "삼성전자 최근 한 달 동안 주가 흐름은 어때?"},
                headers={"Agent-Token": "test-only"},
            )

    response = asyncio.run(request())
    data = response.json()
    assert response.status_code == 200 and data["status"] == "SUCCESS"
    assert data["sourceRef"].startswith("live-kiwoom-paper:005930:DAY:") and data["asOf"]
    assert "최근 30일" in data["answer"] and "1.45%" in data["answer"]
    assert len(llm.calls) == 1 and len(calls) == 2
