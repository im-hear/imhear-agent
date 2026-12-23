from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from imhear_agent import main
from imhear_agent.schemas import MarketResponse
from imhear_agent.tools.documents import news_executor


@pytest.mark.parametrize(
    ("query", "intent"),
    [
        ("삼성전자 뉴스", "NEWS"),
        ("삼성전자 주가와 공시", "ANALYSIS"),
        ("삼성전자 뉴스 보고 살까", "DECISION"),
    ],
)
def test_news_api_empty_and_combined(monkeypatch, query, intent):
    monkeypatch.setenv("AGENT_INTERNAL_TOKEN", "test")
    monkeypatch.setenv("LLM_API_KEY", "test")
    monkeypatch.delenv("SPRING_MARKET_BASE_URL", raising=False)
    if intent != "NEWS":
        monkeypatch.setenv("SPRING_MARKET_BASE_URL", "http://localhost:8080")

    async def market(ctx, **kwargs):
        return ctx, MarketResponse(
            run_id=ctx.run_id,
            context_version=ctx.context_version,
            symbol=ctx.symbol,
            status="NO_DATA",
            message="시세 없음",
        )

    monkeypatch.setattr(main, "analyze_market", market)
    lookup = AsyncMock(return_value=[])
    monkeypatch.setattr(main, "news_executor", lambda ctx: news_executor(ctx, lookup))
    with TestClient(main.app) as client:
        response = client.post(
            "/internal/v1/questions", json={"query": query}, headers={"Agent-Token": "test"}
        )
    body = response.json()
    assert response.status_code == 200 and body["route"]["intent"] == intent
    assert body["news"]["status"] == "NO_DATA"
    assert body["runId"] == body["news"]["runId"]
    assert (body["market"] is None) == (intent == "NEWS")
    if intent == "DECISION":
        assert body["decision"]["status"] == "NO_DATA"
    lookup.assert_awaited_once()
