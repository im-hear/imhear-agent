"""Prepare a paper order through the server-bound trading tools."""

from pydantic_core import to_json

from imhear_agent.schemas import AgentError, TradingResponse
from imhear_agent.schemas.handoff import trading_stop
from imhear_agent.tools.contracts import ToolName, ToolResult
from imhear_agent.tools.trading import (
    CapacityResult,
    DraftResult,
    TradingPort,
    TradingScope,
    trading_executor,
)


async def prepare_paper_order(
    scope: TradingScope, port: TradingPort, *, timeout_seconds: float = 3.0
) -> TradingResponse:
    """Check executable quantity, then dispatch at most one authorized draft write."""
    request = scope.request
    if stop := trading_stop(request):
        return stop
    context = request.context
    identity = {
        "run_id": context.run_id,
        "context_version": context.context_version,
        "symbol": context.symbol,
    }

    def failure(outcome: ToolResult) -> TradingResponse:
        if outcome.status == "NO_DATA":
            return TradingResponse(
                **identity, status="NO_DATA", message="주문 가능 수량을 확인할 수 없습니다."
            )
        return TradingResponse(
            **identity,
            status="BLOCKED" if outcome.status == "BLOCKED" else "FAILED",
            error=outcome.error,
        )

    def denied(code: str, detail: str) -> TradingResponse:
        return TradingResponse(
            **identity,
            status="BLOCKED",
            error=AgentError(code=code, detail=detail, retryable=False),
        )

    if scope.draft_key is None:
        return denied("DRAFT_NOT_CONFIRMED", "주문 초안 생성 조건을 확인해주세요.")
    executor = trading_executor(scope, port, timeout_seconds=timeout_seconds)
    capacity = await executor.run({"name": ToolName.CHECK_ORDER, "arguments": {}})
    if capacity.result is None:
        return failure(capacity)
    available = CapacityResult.model_validate_json(to_json(capacity.result))
    if request.quantity is None or request.quantity > int(available.available_quantity):
        return denied("INSUFFICIENT_CAPACITY", "요청 수량이 주문 가능 수량을 넘습니다.")

    draft = await executor.run({"name": ToolName.CREATE_DRAFT, "arguments": {}})
    if draft.result is None:
        return failure(draft)
    return TradingResponse(
        **identity,
        status="SUCCESS",
        result=DraftResult.model_validate_json(to_json(draft.result)).draft,
    )
