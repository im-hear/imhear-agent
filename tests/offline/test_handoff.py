"""Exercise the public handoff and the same authorization boundary used by the draft port."""

import asyncio
import json
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from pydantic import ValidationError

from imhear_agent.clients.mock import MockLLMClient
from imhear_agent.schemas import (
    DecisionRequest,
    DecisionResponse,
    Draft,
    TradingRequest,
    TradingResponse,
)
from imhear_agent.schemas.common import AgentRole
from imhear_agent.tools.executor import ScopedToolExecutor
from imhear_agent.tools.registry import ToolRegistry
from imhear_agent.tools.trading import AccountBinding, TradingPort, TradingScope, trading_executor
from imhear_agent.workflows.agent import (
    MarketAgent,
    NewsAgent,
    TradingAgent,
    handoff_to_trading,
    merge_analyses,
)

from .scenarios import EXAMPLES, analysis, trading
from .test_decision import SampleDecision


@pytest.fixture
def example():
    return json.loads((EXAMPLES / "analyzed-draft.json").read_text())


def prepare(example):
    joined = DecisionRequest.model_validate(example["analyses"])
    request = TradingRequest(context=joined.context, account=joined.account, **example["terms"])
    return handoff_to_trading(
        request, analyses=joined, decision=DecisionResponse.model_validate(example["decision"])
    )


def binding(request):
    return AccountBinding("mock-user", "mock-account", request.account.account_snapshot_id)


class DraftOnly(TradingAgent):
    async def _run(self, request):
        output = await self.tools.execute(name="create_draft", arguments={})
        ctx = request.context
        return TradingResponse(
            run_id=ctx.run_id,
            context_version=ctx.context_version,
            symbol=ctx.symbol,
            status="SUCCESS",
            result=Draft.model_validate(output["draft"]),
        )


def assert_stopped(request, status):
    tools = AsyncMock(role=AgentRole.TRADING, run_id=request.context.run_id)
    response = asyncio.run(DraftOnly(llm=AsyncMock(), tools=tools).run(request))
    assert response.status == status and response.result is None
    tools.execute.assert_not_called()
    with pytest.raises(ValueError):
        TradingScope(binding(request), request, draft_key=uuid4())
    return response


def test_full_mock_handoff(example):
    data = DecisionRequest.model_validate(example["analyses"])
    ctx = data.context

    class Market(MarketAgent):
        async def _run(self, request):
            return data.market

    class News(NewsAgent):
        async def _run(self, request):
            return data.news

    def run(agent, request, llm=None):
        tools = ScopedToolExecutor(ToolRegistry(), agent.role, ctx.run_id)
        return asyncio.run(agent(llm=llm or AsyncMock(), tools=tools).run(request))

    joined = merge_analyses(ctx, market=run(Market, ctx), news=run(News, ctx), account=data.account)
    llm = MockLLMClient(
        {
            "model": "offline",
            "message": {"role": "assistant", "content": json.dumps(example["decision"]["result"])},
        }
    )
    result = run(SampleDecision, joined, llm)
    assert result == DecisionResponse.model_validate(example["decision"])
    order = TradingRequest(context=ctx, account=data.account, **example["terms"])
    request = handoff_to_trading(order, analyses=joined, decision=result)
    assert request.decision.result.risks == ("단일 가격 관측",)
    assert request.analyses == data and order.decision is None
    scope = TradingScope(binding(request), request, draft_key=uuid4())
    port = AsyncMock(spec=TradingPort)
    port.binding = scope.binding
    port.create_draft.return_value = {
        **example["tradingResponse"]["result"],
        "version": 1,
        "status": "DRAFT",
        "accountId": "mock-account",
        "symbol": ctx.symbol,
        "quantity": "1",
    }
    agent = DraftOnly(llm=AsyncMock(), tools=trading_executor(scope, port))
    assert asyncio.run(agent.run(request)) == TradingResponse.model_validate(
        example["tradingResponse"]
    )
    port.create_draft.assert_awaited_once()


@pytest.mark.parametrize("intent", ["ANALYSIS", "NEWS", "MARKET", "ORDER_DRAFT"])
def test_no_implicit_decision(intent, decision_tools, decision_llm):
    raw = analysis().model_dump()
    raw["context"]["intent"] = intent
    agent = SampleDecision(llm=decision_llm, tools=decision_tools)
    assert asyncio.run(agent.run(DecisionRequest.model_validate(raw))).status == "BLOCKED"
    assert not decision_llm.calls


@pytest.mark.parametrize("intent", ["ANALYSIS", "MARKET", "NEWS", "DECISION", "ANALYZED_DRAFT"])
def test_no_fallback_to_direct_order(intent):
    request = trading().model_dump()
    request["context"]["intent"] = intent
    assert_stopped(TradingRequest.model_validate(request), "BLOCKED")


@pytest.mark.parametrize("direction", ["HOLD", "SELL"])
def test_hold_or_opposite(example, direction):
    example["decision"]["result"]["decision"] = direction
    assert assert_stopped(prepare(example), "BLOCKED").error.code == "DECISION_CONFLICT"


@pytest.mark.parametrize("field", ["side", "quantity", "orderType", "limitPrice"])
def test_missing_terms_never_inferred(example, field):
    if field == "limitPrice":
        example["terms"]["orderType"] = "LIMIT"
    else:
        del example["terms"][field]
    assert assert_stopped(prepare(example), "NEEDS_INPUT").message


@pytest.mark.parametrize(
    "field,value",
    [
        ("runId", "previous"),
        ("contextVersion", "v0"),
        ("symbol", "000660"),
        ("cutoffAt", "2026-12-10T11:00:01+09:00"),
    ],
)
def test_previous_decision_rejected(example, field, value):
    example["decision"][field] = value
    with pytest.raises(ValidationError):
        prepare(example)


def test_legacy_decision_has_no_cutoff(example):
    del example["decision"]["cutoffAt"]
    assert_stopped(prepare(example), "BLOCKED")


def test_unrecognized_evidence_rejected_at_both_boundaries(example):
    example["decision"]["result"]["evidenceRefs"] = ["doc-1@99"]
    request = prepare(example)
    llm = MockLLMClient(
        {
            "model": "offline",
            "message": {"role": "assistant", "content": json.dumps(example["decision"]["result"])},
        }
    )
    tools = ScopedToolExecutor(ToolRegistry(), AgentRole.DECISION, request.context.run_id)
    outcome = asyncio.run(SampleDecision(llm=llm, tools=tools).run(request.analyses))
    assert outcome.error.code == "INVALID_AGENT_OUTPUT"
    assert_stopped(request, "BLOCKED")


@pytest.mark.parametrize("status", ["stale", "sample", "unverified"])
def test_unusable_quote(example, status):
    data = example["analyses"]
    data["context"]["quote"]["status"] = status
    if status == "unverified":
        data["context"]["quote"]["asOf"] = None
        data["market"]["result"]["facts"][0]["name"] = "historical_close"
    request = prepare(example)
    tools = ScopedToolExecutor(ToolRegistry(), AgentRole.DECISION, request.context.run_id)
    llm = AsyncMock()
    result = asyncio.run(SampleDecision(llm=llm, tools=tools).run(request.analyses))
    assert result.status == "INSUFFICIENT_EVIDENCE" and not llm.mock_calls
    assert_stopped(request, "INSUFFICIENT_EVIDENCE")


@pytest.mark.parametrize(
    "status",
    ["NO_DATA", "PARTIAL", "FAILED", "BLOCKED", "NEEDS_INPUT", "STOPPED", "INSUFFICIENT_EVIDENCE"],
)
def test_upstream_status_stops_both_steps(example, status):
    news = example["analyses"]["news"]
    news.update(status=status, message="모의 상태")
    if status != "PARTIAL":
        del news["result"]
    if status in {"PARTIAL", "FAILED", "BLOCKED"}:
        news["error"] = {"code": "SOURCE_FAILURE", "detail": "모의 오류", "retryable": False}
    request = prepare(example)
    expected = "INSUFFICIENT_EVIDENCE" if status == "PARTIAL" else status
    tools = ScopedToolExecutor(ToolRegistry(), AgentRole.DECISION, request.context.run_id)
    llm = AsyncMock()
    result = asyncio.run(SampleDecision(llm=llm, tools=tools).run(request.analyses))
    assert result.status == expected and not llm.mock_calls
    assert_stopped(request, expected)


def test_replaced_snapshot_and_changed_cutoff_rejected(example):
    request = prepare(example)
    for field, key, value in (
        ("account", "accountSnapshotId", "replaced"),
        ("context", "cutoffAt", "2026-12-10T11:01:00+09:00"),
    ):
        raw = request.model_dump()
        raw["analyses"][field][key] = value
        with pytest.raises(ValidationError):
            TradingRequest.model_validate(raw)


def test_denied_draft_never_retried(example):
    request = prepare(example)
    scope = TradingScope(binding(request), request, draft_key=uuid4())
    port = AsyncMock(spec=TradingPort)
    port.binding = AccountBinding("other", "mock-account", request.account.account_snapshot_id)
    agent = DraftOnly(llm=AsyncMock(), tools=trading_executor(scope, port))
    response = asyncio.run(agent.run(request))
    assert response.status == "BLOCKED"
    port.create_draft.assert_not_awaited()


def test_cannot_relabel_analysis_as_direct_request(example):
    data = prepare(example).model_dump()
    data["context"]["intent"] = data["analyses"]["context"]["intent"] = "ORDER_DRAFT"
    assert_stopped(TradingRequest.model_validate(data), "BLOCKED")
