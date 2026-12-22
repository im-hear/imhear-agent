"""The same allowlist controls model exposure and runtime authorization."""

from imhear_agent.clients.llm import ToolDefinition
from imhear_agent.schemas import TradingRequest
from imhear_agent.schemas.common import AgentRole

from .contracts import Tool, ToolName

_ALLOWED = {
    AgentRole.MARKET: frozenset({ToolName.GET_QUOTE, ToolName.GET_CHART}),
    AgentRole.NEWS: frozenset({ToolName.SEARCH_DOCUMENTS}),
    AgentRole.TRADING: frozenset({ToolName.GET_ORDER, ToolName.CHECK_ORDER, ToolName.CREATE_DRAFT}),
    AgentRole.DECISION: frozenset(),
}


class ToolRegistry:
    def __init__(self, *, trading_request: TradingRequest | None = None) -> None:
        self._trading_request = trading_request
        self._tools: dict[ToolName, Tool] = {}

    @property
    def trading_request(self) -> TradingRequest | None:
        return self._trading_request

    def register(self, tool: Tool) -> None:
        tool = Tool.model_validate(tool)
        if tool.name in self._tools:
            raise ValueError(f"Duplicate tool: {tool.name}")
        self._tools[tool.name] = tool

    def get(self, name: str, *, role: AgentRole) -> Tool:
        tool = self._tools.get(name)
        if tool is None:
            raise KeyError("Unknown tool")
        if tool.name not in _ALLOWED.get(role, ()):
            raise PermissionError("Tool not allowed")
        return tool

    def available(self, role: AgentRole) -> tuple[Tool, ...]:
        return tuple(t for t in self._tools.values() if t.name in _ALLOWED.get(role, ()))

    def definitions(self, role: AgentRole) -> tuple[ToolDefinition, ...]:
        return tuple(
            ToolDefinition(
                name=tool.name,
                description=tool.description,
                parameters=tool.input_type.model_json_schema(by_alias=True),
            )
            for tool in self.available(role)
        )
