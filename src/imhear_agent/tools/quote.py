"""Bind get_quote to a server-resolved analysis scope, never to an arbitrary URL."""

from imhear_agent.clients.market import (
    InvalidMarketQuery,
    InvalidQuote,
    MarketError,
    SpringMarketClient,
)
from imhear_agent.schemas import AgentContext, QuoteSnapshot
from imhear_agent.schemas.common import AgentRole, Symbol

from .contracts import (
    Tool,
    ToolExecutionError,
    ToolInputError,
    ToolName,
    ToolNoData,
    ToolOutputError,
    ToolPayload,
)
from .executor import ScopedToolExecutor
from .registry import ToolRegistry


class QuoteInput(ToolPayload):
    symbol: Symbol


class QuoteOutput(ToolPayload):
    quote: QuoteSnapshot


def market_executor(
    client: SpringMarketClient, context: AgentContext, *, allow_sample: bool = False
) -> ScopedToolExecutor:
    """Share only the HTTP client. Each run gets its own tool and registry."""
    context = AgentContext.model_validate(context)

    async def get_quote(query: QuoteInput) -> QuoteOutput:
        if query.symbol != context.symbol:
            raise ToolInputError()
        try:
            quote = await client.get_quote(query.symbol)
        except InvalidMarketQuery as exc:
            raise ToolInputError() from exc
        except InvalidQuote as exc:
            raise ToolOutputError() from exc
        except MarketError as exc:
            raise ToolExecutionError() from exc

        if quote is None:
            raise ToolNoData()
        if quote.status == "sample" and not allow_sample:
            raise ToolOutputError()
        if context.quote is not None and quote != context.quote:
            raise ToolOutputError()
        # Apply the same symbol and cutoff checks as the eventual context handoff.
        AgentContext.model_validate(context.model_copy(update={"quote": quote}))
        return QuoteOutput(quote=quote)

    registry = ToolRegistry()
    registry.register(
        Tool(
            name=ToolName.GET_QUOTE,
            description=(
                "확정된 6자리 KRX 종목의 최근 수신 시세를 조회합니다. "
                "가격, 통화, 출처, 기준 시각과 상태를 유지하고 fresh만 최신 시세로 사용하세요."
            ),
            input_type=QuoteInput,
            output_type=QuoteOutput,
            handler=get_quote,
            timeout_seconds=client.timeout_seconds,
        )
    )
    return ScopedToolExecutor(registry, AgentRole.MARKET, context.run_id)
