"""Offline harness checks. No service credentials or real orders."""

from unittest.mock import AsyncMock

import pytest
from pydantic import Field, ValidationError

from imhear_agent.schemas.common import AgentRole
from imhear_agent.tools.contracts import Tool, ToolGroup, ToolName, ToolPayload, ToolResult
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
    assert [t.name for t in registry.available(AgentRole.MARKET)] == ["get_quote"]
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
