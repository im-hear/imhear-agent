"""Read Spring candles within the analysis scope."""

from imhear_agent.clients.market import (
    InvalidChart,
    InvalidMarketQuery,
    MarketError,
    SpringMarketClient,
)
from imhear_agent.schemas import AgentContext
from imhear_agent.schemas.chart import Chart, ChartQuery
from imhear_agent.schemas.common import KST

from .contracts import (
    Tool,
    ToolExecutionError,
    ToolInputError,
    ToolName,
    ToolNoData,
    ToolOutputError,
    ToolPayload,
)


class ChartInput(ChartQuery, ToolPayload):
    pass


class ChartOutput(ToolPayload):
    chart: Chart


def chart_tool(client: SpringMarketClient, context: AgentContext) -> Tool:
    async def get_chart(query: ChartInput) -> ChartOutput:
        if (
            query.symbol != context.symbol
            or query.end > context.cutoff_at.astimezone(KST).date().isoformat()
        ):
            raise ToolInputError()
        try:
            chart = await client.get_chart(query.symbol, query.interval, query.start, query.end)
        except InvalidMarketQuery as exc:
            raise ToolInputError() from exc
        except InvalidChart as exc:
            raise ToolOutputError() from exc
        except MarketError as exc:
            raise ToolExecutionError() from exc

        if context.quote is not None and context.quote.dataset != chart.dataset:
            raise ToolOutputError()
        if not chart.bars:
            raise ToolNoData()
        if any(bar.fetched_at > context.cutoff_at for bar in chart.bars):
            raise ToolOutputError()
        return ChartOutput(chart=chart)

    return Tool(
        name=ToolName.GET_CHART,
        description=(
            "확정된 KRX 종목의 일봉·주봉·월봉을 조회합니다. KST 시작일·종료일을 포함합니다. "
            "partial은 잘린 봉, inProgress는 진행 중인 봉입니다. 누락 구간은 추정하지 마세요."
        ),
        input_type=ChartInput,
        output_type=ChartOutput,
        handler=get_chart,
        timeout_seconds=client.timeout_seconds,
    )
