"""Server-side capabilities, synthetic Spring responses and no network."""

import asyncio
import logging
from dataclasses import replace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from imhear_agent.schemas.common import AgentRole
from imhear_agent.tools.contracts import ToolAccessDenied, ToolExecutionError
from imhear_agent.tools.executor import ScopedToolExecutor
from imhear_agent.tools.trading import AccountBinding, TradingPort, TradingScope, trading_executor
from imhear_agent.workflows.agent import TradingAgent
from imhear_agent.workflows.paper_trading import prepare_paper_order

from .scenarios import trading


@pytest.fixture
def scope():
    request = trading("limit")
    binding = AccountBinding(
        "member-private", "account-private", request.account.account_snapshot_id
    )
    return TradingScope(binding, request, "order-private", uuid4())


@pytest.fixture
def port(scope):
    client = AsyncMock(spec=TradingPort)
    client.binding = scope.binding
    base = {"accountId": scope.binding.account_id, "symbol": "005930", "side": "BUY"}
    terms = {**base, "orderType": "LIMIT", "limitPrice": "35000"}
    client.get_order.return_value = {
        **base,
        "orderNumber": scope.order_number,
        "quantity": 2,
        "filledQuantity": 1,
        "remainingQuantity": 1,
        "status": "PARTIAL",
    }
    client.check_order.return_value = {
        **terms,
        "availableQuantity": "2",
        "availableAmount": "70000",
        "referencePrice": "35000",
        "fetchedAt": "2026-12-10T02:04:59Z",
    }
    client.create_draft.return_value = {
        **terms,
        "version": 1,
        "status": "DRAFT",
        "draftId": "draft-1",
        "quantity": "2",
    }
    return client


def invoke(tools, name, **args):
    return asyncio.run(tools.run({"name": name, "arguments": args}))


def test_workflow_checks_capacity_before_draft(scope, port):
    port.check_order.return_value["availableQuantity"] = "1"
    result = asyncio.run(prepare_paper_order(scope, port))
    assert result.error.code == "INSUFFICIENT_CAPACITY"
    port.create_draft.assert_not_awaited()

    port.check_order.return_value["availableQuantity"] = "2"
    result = asyncio.run(prepare_paper_order(scope, port))
    assert result.status == "SUCCESS"
    assert result.result.draft_id == "draft-1"
    result = asyncio.run(prepare_paper_order(scope, port))
    assert result.status == "BLOCKED"
    port.create_draft.assert_awaited_once()


def test_projection_and_private_binding(scope, port, caplog):
    caplog.set_level(logging.INFO)
    tools = trading_executor(scope, port)
    specs = tools.registry.definitions(AgentRole.TRADING)
    assert {s.name for s in specs} == {"get_order", "check_order", "create_draft"}
    assert all(s.parameters["properties"] == {} for s in specs)
    order = invoke(tools, "get_order")
    assert order.result["filledQuantity"] == 1
    port.get_order.assert_awaited_once_with(scope.order_number)
    capacity = invoke(tools, "check_order")
    assert capacity.result["availableQuantity"] == "2"
    terms = {"symbol": "005930", "side": "BUY", "orderType": "LIMIT", "limitPrice": "35000"}
    port.check_order.assert_awaited_once_with(terms)
    draft = invoke(tools, "create_draft")
    assert draft.result["draft"]["draftId"] == "draft-1"
    port.create_draft.assert_awaited_once_with({**terms, "quantity": "2"}, key=str(scope.draft_key))
    visible = caplog.text + repr(
        (scope, scope.binding, tools, specs, order.result, capacity.result, draft.result)
    )
    for value in (
        "member-private",
        "account-private",
        "order-private",
        str(scope.draft_key),
        scope.binding.snapshot_id,
    ):
        assert value not in visible


@pytest.mark.parametrize("field", ["member_id", "account_id", "snapshot_id"])
def test_binding_mismatch_before_dispatch(scope, port, field):
    tools = trading_executor(scope, port)
    port.binding = replace(scope.binding, **{field: "other"})
    for name in ("check_order", "create_draft", "get_order"):
        assert invoke(tools, name).status == "BLOCKED"
        getattr(port, name).assert_not_awaited()


def test_grants_are_explicit(scope, port):
    with pytest.raises(ValueError):
        replace(scope, binding=replace(scope.binding, snapshot_id="wrong"))
    with pytest.raises(ValueError):
        replace(scope, request=trading("missing_type"))
    ctx = scope.request.context.model_copy(update={"intent": "MARKET"})
    with pytest.raises(ValueError):
        replace(scope, request=scope.request.model_copy(update={"context": ctx}))
    read = TradingScope(scope.binding, scope.request)
    tools = trading_executor(read, port)
    assert [s.name for s in tools.registry.definitions(tools.role)] == ["check_order"]
    assert invoke(tools, "create_draft").error.code == "TOOL_NOT_FOUND"
    port.create_draft.assert_not_awaited()


@pytest.mark.parametrize(
    "field", ["accountId", "memberId", "token", "symbol", "quantity", "idempotencyKey"]
)
def test_cannot_override_server_terms(scope, port, field, caplog):
    caplog.set_level(logging.INFO)
    result = invoke(trading_executor(scope, port), "create_draft", **{field: "secret-input"})
    assert result.error.code == "INVALID_TOOL_INPUT"
    assert "secret-input" not in caplog.text
    port.create_draft.assert_not_awaited()


@pytest.mark.parametrize("role", [AgentRole.NEWS, AgentRole.MARKET, AgentRole.DECISION])
def test_role_denied(scope, port, role):
    registry = trading_executor(scope, port).registry
    assert not registry.definitions(role)
    for name in ("check_order", "create_draft", "get_order"):
        assert (
            invoke(ScopedToolExecutor(registry, role, scope.request.context.run_id), name).status
            == "BLOCKED"
        )
        getattr(port, name).assert_not_awaited()


@pytest.mark.parametrize("field", ["symbol", "context_version", "run_id"])
def test_agent_rejects_swapped_request(scope, port, field):
    class Probe(TradingAgent):
        async def _run(self, request):
            pytest.fail("must reject before LLM or tool access")

    data = scope.request.model_dump(by_alias=False)
    data["context"][field] = "000660" if field == "symbol" else "wrong"
    data["account"]["symbol"] = data["context"]["symbol"]
    agent = Probe(llm=AsyncMock(), tools=trading_executor(scope, port))
    result = asyncio.run(agent.run(scope.request.model_validate(data)))
    assert result.error.code == "TOOL_SCOPE_MISMATCH"


@pytest.mark.parametrize("name", ["check_order", "get_order"])
def test_missing_denied_invalid(scope, port, name, caplog):
    tools = trading_executor(scope, port)
    call = getattr(port, name)
    call.return_value["accountId"] = "other"
    assert invoke(tools, name).error.code == "INVALID_TOOL_OUTPUT"
    call.return_value = None
    assert invoke(tools, name).status == "NO_DATA"
    call.side_effect = ToolAccessDenied("secret-credentials")
    assert invoke(tools, name).status == "BLOCKED"
    assert "secret-credentials" not in caplog.text


@pytest.mark.parametrize("failure", [ToolExecutionError("private"), TimeoutError(), None])
def test_unknown_never_redispatched(scope, port, failure):
    port.create_draft.side_effect = failure
    port.create_draft.return_value["quantity"] = "3"
    first = invoke(trading_executor(scope, port), "create_draft")
    assert first.error.code == "DRAFT_OUTCOME_UNKNOWN" and not first.error.retryable
    assert invoke(trading_executor(scope, port), "create_draft").status == "BLOCKED"
    port.create_draft.assert_awaited_once()


@pytest.mark.parametrize("cancel", [False, True])
def test_timeout_or_cancellation_keeps_claim(scope, port, cancel):
    async def run():
        started = asyncio.Event()

        async def stalled(*args, **kwargs):
            started.set()
            await asyncio.Event().wait()

        port.create_draft.side_effect = stalled
        tools = trading_executor(scope, port, timeout_seconds=1 if cancel else 0.01)
        task = asyncio.create_task(tools.run({"name": "create_draft", "arguments": {}}))
        await asyncio.wait_for(started.wait(), timeout=1)
        if cancel:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            assert (await task).error.code == "DRAFT_OUTCOME_UNKNOWN"

    asyncio.run(run())
    assert invoke(trading_executor(scope, port), "create_draft").status == "BLOCKED"
    port.create_draft.assert_awaited_once()


def test_concurrent_claim(scope, port):
    async def race():
        return await asyncio.gather(
            *(
                trading_executor(scope, port).run({"name": "create_draft", "arguments": {}})
                for _ in range(10)
            )
        )

    results = asyncio.run(race())
    assert [r.status for r in results].count("SUCCESS") == 1
    assert [r.status for r in results].count("BLOCKED") == 9
    port.create_draft.assert_awaited_once()


def test_registry_cannot_move_to_another_run(scope, port):
    registry = trading_executor(scope, port).registry
    with pytest.raises(ValueError):
        ScopedToolExecutor(registry, AgentRole.TRADING, "unrelated")


def test_market_order_and_zero_capacity(scope, port):
    scope = replace(scope, request=trading())
    terms = {"symbol": "005930", "side": "BUY", "orderType": "MARKET"}
    port.check_order.return_value.update(
        **terms, limitPrice=None, availableAmount="0", availableQuantity="0"
    )
    tools = trading_executor(scope, port)
    result = invoke(tools, "check_order")
    assert result.status == "SUCCESS" and result.result["availableQuantity"] == "0"
    port.check_order.assert_awaited_once_with(terms)
    port.create_draft.assert_not_awaited()


@pytest.mark.parametrize(
    "name,change",
    [
        ("get_order", {"orderNumber": "wrong"}),
        ("get_order", {"symbol": "000660"}),
        ("get_order", {"filledQuantity": 2}),
        ("get_order", {"status": "FILLED"}),
        ("check_order", {"limitPrice": "30000"}),
        ("check_order", {"availableAmount": 0.1}),
        ("check_order", {"fetchedAt": "2026-12-10T02:04:59"}),
    ],
)
def test_invalid_read_results(scope, port, name, change):
    getattr(port, name).return_value.update(change)
    result = invoke(trading_executor(scope, port), name)
    assert result.error.code == "INVALID_TOOL_OUTPUT" and result.result is None
