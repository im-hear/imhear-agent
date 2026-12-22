"""Bind market tools to a server-resolved analysis scope, never to an arbitrary URL."""

from imhear_agent.clients.market import (
    InvalidMarketQuery,
    InvalidQuote,
    MarketError,
    SpringMarketClient,
)
from imhear_agent.schemas import AgentContext, QuoteSnapshot
from imhear_agent.schemas.common import AgentRole, Symbol

from .chart import chart_tool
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
                "전일 종가·등락은 AVAILABLE일 때만, 최신 가격은 fresh일 때만 사용하세요."
            ),
            input_type=QuoteInput,
            output_type=QuoteOutput,
            handler=get_quote,
            timeout_seconds=client.timeout_seconds,
        )
    )
    registry.register(chart_tool(client, context))
    return ScopedToolExecutor(registry, AgentRole.MARKET, context.run_id)
