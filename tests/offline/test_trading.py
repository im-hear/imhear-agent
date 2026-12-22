"""A scripted draft handoff. No external clients, approvals or order submission."""

import asyncio

import pytest

from imhear_agent.clients.llm import LLMRequest, Message
from imhear_agent.schemas import AgentError, TradingRequest, TradingResponse
from imhear_agent.tools.contracts import ToolName
from imhear_agent.tools.executor import ScopedToolExecutor
from imhear_agent.workflows.agent import TradingAgent

from .harness import AccountResult, DraftResult, check_client, trading_tools


class SampleTrading(TradingAgent):
    tools: ScopedToolExecutor

    async def _run(self, request: TradingRequest) -> TradingResponse:
        ctx = request.context
        scope = dict(run_id=ctx.run_id, context_version=ctx.context_version, symbol=ctx.symbol)
        # In this fixture only, a missing projection represents an explicit denial.
        if request.account is None:
            return TradingResponse(
                **scope,
                status="BLOCKED",
                error=AgentError(
                    code="ACCOUNT_DENIED", detail="모의 계좌 접근 거부", retryable=False
                ),
            )
        if prompt := request.input_prompt():
            return TradingResponse(**scope, status="NEEDS_INPUT", message=prompt)

        definitions = self.tools.registry.definitions(self.role)
        reply = await self.llm.generate(
            LLMRequest(
                messages=(Message(role="user", content="모의 주문 가능 금액 확인"),),
                tools=tuple(t for t in definitions if t.name == ToolName.CHECK_ORDER),
            )
        )
        (call,) = reply.message.tool_calls
        checked = await self.tools.execute(name=call.name, arguments=call.arguments)
        assert AccountResult.model_validate(checked).account == request.account
        raw = await self.tools.execute(
            name=ToolName.CREATE_DRAFT,
            arguments=request.model_dump(
                include={"side", "quantity", "order_type", "limit_price"}, exclude_none=True
            ),
        )
        return TradingResponse(
            **scope, status="SUCCESS", result=DraftResult.model_validate(raw).draft
        )


def handler(tools, name):
    return tools.registry.get(name, role=tools.role).handler


@pytest.mark.parametrize(
    ("trading_request", "terms"),
    [
        ("ready", {"orderType": "MARKET"}),
        ("limit", {"orderType": "LIMIT", "limitPrice": "35000"}),
    ],
    indirect=["trading_request"],
)
def test_draft(trading_request, terms, mock_llm, tool_executor):
    agent = SampleTrading(llm=mock_llm, tools=tool_executor)
    response = asyncio.run(agent.run(trading_request))
    assert response.status == "SUCCESS"
    assert response.result.model_dump(exclude_none=True) == {
        "draftId": "mock-draft",
        "quantity": 2,
        "side": "BUY",
        **terms,
    }
    (record,) = mock_llm.calls
    assert [t.name for t in record.request.tools] == ["check_order"]
    handler(tool_executor, "check_order").assert_awaited_once()
    handler(tool_executor, "create_draft").assert_awaited_once()


@pytest.mark.parametrize(
    ("trading_request", "status"),
    [
        ("denied", "BLOCKED"),
        ("missing_side", "NEEDS_INPUT"),
        ("missing_quantity", "NEEDS_INPUT"),
        ("missing_type", "NEEDS_INPUT"),
        ("missing_price", "NEEDS_INPUT"),
    ],
    indirect=["trading_request"],
)
def test_no_side_effects(trading_request, status, mock_llm, tool_executor):
    agent = SampleTrading(llm=mock_llm, tools=tool_executor)
    response = asyncio.run(agent.run(trading_request))
    assert response.status == status
    if status == "NEEDS_INPUT":
        assert response.message == trading_request.input_prompt()
    assert not mock_llm.calls
    handler(tool_executor, "check_order").assert_not_awaited()
    handler(tool_executor, "create_draft").assert_not_awaited()


@pytest.mark.parametrize(
    ("failure", "code", "draft_calls"),
    [
        (ToolName.CHECK_ORDER, "TOOL_FAILED", 0),
        (ToolName.CREATE_DRAFT, "DRAFT_OUTCOME_UNKNOWN", 1),
    ],
)
def test_dependency_failure(trading_request, mock_llm, failure, code, draft_calls):
    tools = trading_tools(trading_request, fail=failure)
    response = asyncio.run(SampleTrading(llm=mock_llm, tools=tools).run(trading_request))
    assert response.status == "FAILED"
    assert response.error.code == code and not response.error.retryable
    assert handler(tools, "create_draft").await_count == draft_calls


def test_isolated_runs(trading_request):
    async def run():
        clients = [check_client(), check_client()]
        tools = [
            trading_tools(trading_request),
            trading_tools(trading_request, fail=ToolName.CHECK_ORDER),
        ]
        responses = await asyncio.gather(
            *(
                SampleTrading(llm=client, tools=executor).run(trading_request)
                for client, executor in zip(clients, tools, strict=True)
            )
        )
        assert [response.status for response in responses] == ["SUCCESS", "FAILED"]
        assert [len(client.calls) for client in clients] == [1, 1]
        assert [handler(t, "create_draft").await_count for t in tools] == [1, 0]

    asyncio.run(run())
