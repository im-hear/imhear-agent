"""Check that the installed application can serve its framework metadata."""

import pytest
from fastapi.testclient import TestClient

from imhear_agent.main import app


def test_openapi_is_available_without_external_services():
    with TestClient(app) as client:
        response = client.get("/openapi.json")
    assert response.status_code == 200
    assert response.json()["info"]["title"] == "imhear-agent"
    assert "/internal/v1/questions" in response.json()["paths"]


@pytest.mark.parametrize(
    "query",
    [
        "삼성전자 매수 초안",
        "삼성전자 지정가 70,000원 2주 매수",
        "삼성전자 모의 매수",
        "삼성전자 2주 매수",
    ],
)
def test_question_intake_requires_internal_token(monkeypatch, query):
    monkeypatch.setenv("AGENT_INTERNAL_TOKEN", "test-only-token")
    with TestClient(app) as client:
        path = "/internal/v1/questions"
        data = {"query": query}
        assert client.post(path, json=data).status_code == 401
        result = client.post(path, json=data, headers={"Agent-Token": "test-only-token"})
    assert result.status_code == 200
    assert result.json()["route"]["intent"] == "ORDER_DRAFT"
    assert result.json()["route"]["symbol"] == "005930"
    assert result.json().get("run_id") is None


def test_question_api_exposes_no_order_execution_route(monkeypatch):
    monkeypatch.setenv("AGENT_INTERNAL_TOKEN", "test-only-token")
    with TestClient(app) as client:
        assert set(client.get("/openapi.json").json()["paths"]) == {
            "/internal/v1/questions",
            "/internal/v1/market/analysis",
        }
        result = client.post(
            "/internal/v1/questions",
            json={"query": "삼성전자 매수 초안", "accountId": "test-account"},
            headers={"Agent-Token": "test-only-token"},
        )
    assert result.status_code == 422


def test_market_only(monkeypatch):
    monkeypatch.setenv("AGENT_INTERNAL_TOKEN", "local-test")
    headers = {"Agent-Token": "local-test"}
    path = "/internal/v1/market/analysis"
    with TestClient(app) as c:
        body = {"query": "삼성전자 3개월 분석", "symbol": "005930"}
        assert c.post(path, json=body).status_code == 401
        monkeypatch.delenv("SPRING_MARKET_BASE_URL", raising=False)
        assert c.post(path, json=body, headers=headers).status_code == 503
        for query in ["삼성전자 주문", "카카오 한달", "삼전 두달", "삼전 뉴스"]:
            r = c.post(path, json=body | {"query": query}, headers=headers)
            assert r.json()["status"] == "CLARIFY"
