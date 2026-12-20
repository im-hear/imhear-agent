"""Function-scoped pytest fixtures for tests in this directory."""

import json
import socket

import pytest

from imhear_agent.clients.mock import MockLLMClient
from imhear_agent.schemas.common import AgentRole
from imhear_agent.tools.executor import ScopedToolExecutor
from imhear_agent.tools.registry import ToolRegistry

from .harness import check_client, trading_tools
from .scenarios import EXAMPLES, analysis, trading


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def reject(*args, **kwargs):
        raise AssertionError("Network access in offline scenario")

    monkeypatch.setattr(socket, "getaddrinfo", reject)
    for method in ("connect", "connect_ex", "sendto"):
        monkeypatch.setattr(socket.socket, method, reject)


@pytest.fixture
def decision_request():
    return analysis()


@pytest.fixture
def agent_context(decision_request):
    return decision_request.context


@pytest.fixture
def trading_request(request):
    return trading(getattr(request, "param", "ready"))


@pytest.fixture
def mock_llm():
    return check_client()


@pytest.fixture
def tool_executor(trading_request):
    return trading_tools(trading_request)


@pytest.fixture
def decision_tools(agent_context):
    return ScopedToolExecutor(ToolRegistry(), AgentRole.DECISION, agent_context.run_id)


@pytest.fixture
def decision_llm():
    data = json.loads((EXAMPLES / "agent-results.json").read_text(encoding="utf-8"))
    return MockLLMClient(
        {
            "model": "offline",
            "message": {"role": "assistant", "content": json.dumps(data["decision"]["result"])},
        }
    )


@pytest.fixture
def quote_json():
    """Synthetic response matching Spring MarketData.Quote v1."""
    return {
        "schemaVersion": 1,
        "dataset": "live-paper",
        "symbol": "005930",
        "price": "123456789012",
        "currency": "KRW",
        "asOf": "2026-12-10T01:59:00Z",
        "receivedAt": "2026-12-10T01:59:01Z",
        "eventId": "a" * 64,
        "source": "kis-ticks",
        "status": "fresh",
        "coverage": "unknown",
        "sample": False,
        "maxAgeSeconds": 30,
        "policyVersion": "provisional-v1",
        "previousClose": None,
        "chartAsOf": "2026-12-10T01:59:00Z",
        "sourceEventId": "a" * 64,
        "orderKey": None,
    }
