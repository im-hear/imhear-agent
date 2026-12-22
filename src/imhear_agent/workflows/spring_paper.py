"""Connect an authenticated Spring request to the draft-only workflow."""

from uuid import UUID

import httpx

from imhear_agent.clients.spring_trading import SpringTradingPort
from imhear_agent.schemas import TradingRequest, TradingResponse
from imhear_agent.schemas.handoff import trading_stop
from imhear_agent.tools.trading import TradingScope
from imhear_agent.workflows.paper_trading import prepare_paper_order


async def create_spring_paper_draft(
    client: httpx.AsyncClient,
    *,
    access_token: str,
    account_id: UUID,
    request: TradingRequest,
    draft_key: UUID,
) -> TradingResponse:
    """Called by the trusted server after confirmation and snapshot creation."""
    if stop := trading_stop(request):
        return stop
    if request.account is None:
        return TradingResponse(
            run_id=request.context.run_id,
            context_version=request.context.context_version,
            symbol=request.context.symbol,
            status="NEEDS_INPUT",
            message="서버에서 확인한 모의계좌 정보가 필요합니다.",
        )
    port = await SpringTradingPort.bind(
        client, access_token, account_id=account_id, snapshot_id=request.account.account_snapshot_id
    )
    scope = TradingScope(binding=port.binding, request=request, draft_key=draft_key)
    # Match the order UI budget for Spring's broker lookup and persisted draft.
    return await prepare_paper_order(scope, port, timeout_seconds=32.0)
