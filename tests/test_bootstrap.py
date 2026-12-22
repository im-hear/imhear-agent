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


@pytest.mark.parametrize("query", ["삼성전자 매수 초안", "삼성전자 지정가 70,000원 2주 매수"])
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
        assert set(client.get("/openapi.json").json()["paths"]) == {"/internal/v1/questions"}
        result = client.post(
            "/internal/v1/questions",
            json={"query": "삼성전자 매수 초안", "accountId": "test-account"},
            headers={"Agent-Token": "test-only-token"},
        )
    assert result.status_code == 422
