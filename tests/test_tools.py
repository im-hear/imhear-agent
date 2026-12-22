"""Offline harness checks. No service credentials or real orders."""

import asyncio
import logging
from decimal import Decimal
from enum import StrEnum
from unittest.mock import AsyncMock

import pytest
from pydantic import Field, ValidationError

from imhear_agent.clients.llm import LLMRequest, Message
from imhear_agent.clients.mock import MockLLMClient
from imhear_agent.schemas.common import AgentRole
from imhear_agent.tools.contracts import (
    Tool,
    ToolExecutionError,
    ToolGroup,
    ToolName,
    ToolPayload,
    ToolRequest,
    ToolResult,
)
from imhear_agent.tools.executor import ScopedToolExecutor
from imhear_agent.tools.registry import ToolRegistry


class Query(ToolPayload):
    document_id: int = Field(gt=0)


class Document(ToolPayload):
    title: str = Field(min_length=1)


def make_tool(name=ToolName.SEARCH_DOCUMENTS, **kwargs):
    return Tool(
        name=name,
        description="테스트 문서 조회",
        input_type=Query,
        output_type=Document,
        handler=AsyncMock(return_value={"title": " 공시 "}),
        timeout_seconds=kwargs.get("timeout", 1),
    )


def test_registry():
    registry = ToolRegistry()
    tool = make_tool()
    registry.register(tool)
    with pytest.raises(ValueError, match="Duplicate"):
        registry.register(make_tool())
    with pytest.raises(KeyError):
        registry.get("get_quote", role=AgentRole.MARKET)
    with pytest.raises(PermissionError):
        registry.get(tool.name, role=AgentRole.TRADING)
    assert registry.get(tool.name, role=AgentRole.NEWS).handler is tool.handler
    (spec,) = registry.definitions(AgentRole.NEWS)
    assert spec.name == "search_documents"
    assert spec.parameters["required"] == ["documentId"]
    assert spec.parameters["additionalProperties"] is False


def test_allowlist():
    registry = ToolRegistry()
    for name in ToolName:
        registry.register(make_tool(name))
    assert {name.group for name in ToolName} == set(ToolGroup)
    assert {t.name for t in registry.available(AgentRole.MARKET)} == {"get_quote", "get_chart"}
    assert [t.name for t in registry.available(AgentRole.NEWS)] == ["search_documents"]
    assert not registry.definitions(AgentRole.DECISION)
    assert {t.name for t in registry.definitions(AgentRole.TRADING)} == {
        "get_order",
        "check_order",
        "create_draft",
    }


@pytest.mark.parametrize("name", ["approve_order", "execute_order", "http", " get_quote"])
def test_unreviewed_operations_cannot_register(name):
    with pytest.raises(ValidationError):
        make_tool(name)


def test_invalid_contracts():
    with pytest.raises(ValidationError):
        make_tool(timeout=float("inf"))
    with pytest.raises(ValidationError):
        ToolResult(run_id="test", status="FAILED", result={})


def scoped(tool, role=AgentRole.NEWS):
    registry = ToolRegistry()
    registry.register(tool)
    return ScopedToolExecutor(registry, role, "test-run")


def invoke(tool, arguments, role=AgentRole.NEWS):
    executor = scoped(tool, role)
    return asyncio.run(executor.run(ToolRequest(name=tool.name, arguments=arguments)))


class Side(StrEnum):
    BUY = "BUY"
    SELL = "SELL"


class OrderCheck(ToolPayload):
    limit_price: Decimal
    side: Side


@pytest.fixture
def order_check():
    return Tool(
        name=ToolName.CHECK_ORDER,
        description="모의 입력 검증",
        input_type=OrderCheck,
        output_type=ToolPayload,
        handler=AsyncMock(return_value={}),
        timeout_seconds=1,
    )


@pytest.mark.parametrize("price", ["123.45", "123.450000000000000001", 123.45])
def test_json_decimal_and_enum_reach_handler(order_check, price):
    executor = scoped(order_check, AgentRole.TRADING)
    (spec,) = executor.registry.definitions(executor.role)
    assert set(spec.parameters["properties"]) == {"limitPrice", "side"}
    request = {"name": spec.name, "arguments": {"limitPrice": price, "side": "BUY"}}
    outcome = asyncio.run(executor.run(request))
    assert outcome.status == "SUCCESS"
    order_check.handler.assert_awaited_once()
    (payload,) = order_check.handler.await_args.args
    assert isinstance(payload.limit_price, Decimal)
    assert payload.limit_price == Decimal(str(price))
    assert payload.side is Side.BUY


@pytest.mark.parametrize(
    "arguments",
    [
        {"limitPrice": True, "side": "BUY"},
        {"limitPrice": "invalid", "side": "BUY"},
        {"limitPrice": "\ud800", "side": "BUY"},
        {"limitPrice": "123.45", "side": "OTHER"},
        {"limitPrice": "123.45", "side": 1},
        {"limit_price": "123.45", "side": "BUY"},
    ],
)
def test_invalid_order_check_never_reaches_handler(order_check, arguments):
    outcome = invoke(order_check, arguments, AgentRole.TRADING)
    assert outcome.error.code == "INVALID_TOOL_INPUT"
    order_check.handler.assert_not_awaited()


def test_success_and_safe_logs(caplog):
    caplog.set_level(logging.INFO)
    tool = make_tool()
    result = invoke(tool, {"documentId": 123456789})
    assert result.status == "SUCCESS"
    assert result.result == {"title": " 공시 "}
    tool.handler.assert_awaited_once_with(Query(document_id=123456789))
    assert "runId=test-run tool=search_documents durationMs=" in caplog.text
    assert "status=SUCCESS" in caplog.text
    assert "123456789" not in caplog.text and "공시" not in caplog.text


@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"documentId": "1"},
        {"documentId": 0},
        {"document_id": 1},
        {"documentId": 1, "userId": "other"},
        {"documentId": 1, "role": "trading"},
    ],
)
def test_invalid_input(arguments):
    tool = make_tool()
    outcome = invoke(tool, arguments)
    assert outcome.error.code == "INVALID_TOOL_INPUT"
    tool.handler.assert_not_awaited()


@pytest.mark.parametrize(
    "raw",
    [None, {"title": 1}, {"title": "a", "extra": "private"}, Document.model_construct(title=0)],
)
def test_invalid_output(raw):
    tool = make_tool()
    tool.handler.return_value = raw
    outcome = invoke(tool, {"documentId": 1})
    assert outcome.error.code == "INVALID_TOOL_OUTPUT"
    assert outcome.result is None


def test_blocked_before_invocation_and_redacted(caplog):
    caplog.set_level(logging.INFO)
    tool = make_tool(ToolName.CREATE_DRAFT)
    executor = scoped(tool)
    for request, code in [
        ({"name": "create_draft", "arguments": {"documentId": 1}}, "TOOL_FORBIDDEN"),
        ({"name": "private", "arguments": {}}, "TOOL_NOT_FOUND"),
        ({"name": "create_draft", "arguments": {}, "runId": "private"}, "INVALID_TOOL_INPUT"),
    ]:
        outcome = asyncio.run(executor.run(request))
        assert outcome.error.code == code
        assert not outcome.error.retryable
    assert "status=BLOCKED" in caplog.text
    assert "private" not in caplog.text
    tool.handler.assert_not_awaited()


@pytest.mark.parametrize("draft", [False, True])
def test_timeout_without_retry(draft):
    async def hang(_):
        await asyncio.Event().wait()

    tool = make_tool(ToolName.CREATE_DRAFT if draft else ToolName.SEARCH_DOCUMENTS, timeout=0.01)
    tool.handler.side_effect = hang
    outcome = invoke(tool, {"documentId": 1}, AgentRole.TRADING if draft else AgentRole.NEWS)
    assert outcome.error.code == ("DRAFT_OUTCOME_UNKNOWN" if draft else "TOOL_TIMEOUT")
    assert not outcome.error.retryable
    tool.handler.assert_awaited_once()


def test_safe_failure(caplog):
    caplog.set_level(logging.INFO)
    tool = make_tool()
    tool.handler.side_effect = ToolExecutionError("private")
    outcome = invoke(tool, {"documentId": 1})
    assert outcome.error.code == "TOOL_FAILED"
    assert "private" not in outcome.model_dump_json() + caplog.text
    tool.handler.assert_awaited_once()


@pytest.mark.parametrize("error", [asyncio.CancelledError, RuntimeError])
def test_propagates_cancellation_and_bugs(error):
    tool = make_tool(ToolName.CREATE_DRAFT)
    tool.handler.side_effect = error()
    with pytest.raises(error):
        invoke(tool, {"documentId": 1}, AgentRole.TRADING)
    tool.handler.assert_awaited_once()


def test_llm_tool_call_and_result():
    tool = make_tool()
    executor = scoped(tool)
    client = MockLLMClient(
        {
            "model": "mock",
            "message": {
                "role": "assistant",
                "toolCalls": [{"id": "c1", "name": tool.name, "arguments": {"documentId": 1}}],
            },
        }
    )
    request = LLMRequest(
        messages=(Message(role="user", content="문서 제목 조회"),),
        tools=executor.registry.definitions(executor.role),
    )
    reply = asyncio.run(client.generate(request))
    (call,) = reply.message.tool_calls
    data = asyncio.run(executor.execute(name=call.name, arguments=call.arguments))
    assert data == {"title": " 공시 "}
    tool.handler.assert_awaited_once()
