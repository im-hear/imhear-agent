"""In-memory adapters bound to a single synthetic request."""

from unittest.mock import AsyncMock

from imhear_agent.clients.drafts import draft_body, parse_draft
from imhear_agent.clients.mock import MockLLMClient
from imhear_agent.schemas import AccountSnapshot, Draft, TradingRequest
from imhear_agent.schemas.common import AgentRole
from imhear_agent.schemas.trading import OrderType, Quantity, Side, Won
from imhear_agent.tools.contracts import Tool, ToolExecutionError, ToolName, ToolPayload
from imhear_agent.tools.executor import ScopedToolExecutor
from imhear_agent.tools.registry import ToolRegistry


class OrderInput(ToolPayload):
    side: Side
    quantity: Quantity
    order_type: OrderType
    limit_price: Won | None = None


class AccountResult(ToolPayload):
    account: AccountSnapshot


class DraftResult(ToolPayload):
    draft: Draft


def check_client() -> MockLLMClient:
    return MockLLMClient(
        {
            "model": "offline",
            "message": {
                "role": "assistant",
                "toolCalls": [{"id": "check-1", "name": "check_order", "arguments": {}}],
            },
        }
    )


def trading_tools(request: TradingRequest, *, fail: ToolName | None = None) -> ScopedToolExecutor:
    registry = ToolRegistry()

    async def check(_):
        if request.account is None or fail == ToolName.CHECK_ORDER:
            raise ToolExecutionError()
        return AccountResult(account=request.account)

    async def draft(order: OrderInput):
        if (
            request.account is None
            or fail == ToolName.CREATE_DRAFT
            or order.model_dump() != request.model_dump(include=set(OrderInput.model_fields))
        ):
            raise ToolExecutionError()
        response = {**draft_body(request), "version": 1, "status": "DRAFT", "draftId": "mock-draft"}
        return DraftResult(draft=parse_draft(request, response))

    for name, inputs, outputs, handler in (
        (ToolName.CHECK_ORDER, ToolPayload, AccountResult, check),
        (ToolName.CREATE_DRAFT, OrderInput, DraftResult, draft),
    ):
        registry.register(
            Tool(
                name=name,
                description=f"테스트 전용 {name}",
                input_type=inputs,
                output_type=outputs,
                handler=AsyncMock(side_effect=handler),
                timeout_seconds=1,
            )
        )
    return ScopedToolExecutor(registry, AgentRole.TRADING, request.context.run_id)
