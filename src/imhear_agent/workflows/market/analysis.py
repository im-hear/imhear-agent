"""Pin the quote once and share that exact context with later analysis steps."""

from imhear_agent.clients.llm import LLMClient
from imhear_agent.clients.market import SpringMarketClient
from imhear_agent.schemas import AgentContext, AgentError, MarketAnalysis, MarketResponse
from imhear_agent.schemas.chart import ChartQuery
from imhear_agent.tools.chart import ChartOutput
from imhear_agent.tools.executor import ToolCallError
from imhear_agent.tools.quote import QuoteOutput, market_executor
from imhear_agent.workflows.agent import MarketAgent, ToolExecutor

from .evidence import Horizon, chart_facts, chart_query, quote_facts
from .interpretation import interpret

_RECOVERABLE = {"TOOL_FAILED", "TOOL_TIMEOUT"}


class MarketAnalysisAgent(MarketAgent):
    def __init__(
        self,
        *,
        llm: LLMClient,
        tools: ToolExecutor,
        horizon: Horizon = Horizon.RECENT,
        quote_error: AgentError | None = None,
    ):
        super().__init__(llm=llm, tools=tools)
        self.horizon = Horizon(horizon)
        self.quote_error = quote_error

    async def _run(self, request: AgentContext) -> MarketResponse:
        scope = dict(
            run_id=request.run_id, context_version=request.context_version, symbol=request.symbol
        )
        query = chart_query(request, self.horizon)
        facts = quote_facts(request.quote)
        issues = []
        failure = self.quote_error
        if failure:
            issues.append("현재가 조회에 실패했습니다.")
        elif not request.quote:
            issues.append("현재가가 수집되지 않았습니다.")
        elif not facts:
            issues.append(f"시세 상태가 {request.quote.status}여서 현재가를 제외했습니다.")
        elif request.quote.previous_close_status != "AVAILABLE":
            issues.append("전일 대비 등락을 확인할 수 없습니다.")

        try:
            raw = await self.tools.execute(name="get_chart", arguments=query.model_dump())
        except ToolCallError as exc:
            error = exc.outcome.error
            if exc.outcome.status == "NO_DATA":
                issues.append("조회 기간에 관측된 봉이 없습니다.")
            elif error and error.code in _RECOVERABLE and exc.outcome.status == "FAILED":
                failure = error
                issues.append("차트 조회에 실패했습니다.")
            else:
                raise
        else:
            chart = ChartOutput.model_validate(raw).chart
            if (
                chart.model_dump(include=set(ChartQuery.model_fields)) != query.model_dump()
                or any(bar.fetched_at > request.cutoff_at for bar in chart.bars)
                or (request.quote and request.quote.dataset != chart.dataset)
            ):
                return self._failure(request, "INVALID_TOOL_OUTPUT", "차트가 분석 범위와 다릅니다.")
            if any(bar.partial or bar.in_progress for bar in chart.bars):
                issues.append("잘리거나 진행 중인 봉은 제외했습니다.")
            history = chart_facts(chart)
            if not history:
                issues.append("기간 비교에 필요한 완료 봉이 부족합니다.")
            elif not any(f.name == "daily_volume_change_rate" for f in history):
                issues.append("첫 봉의 거래량이 없어 거래량 변화율을 제외했습니다.")
            facts.extend(history)

        if not any(f.name in {"change_amount", "period_change_rate"} for f in facts):
            if failure:
                return MarketResponse(**scope, status="FAILED", error=failure)
            return MarketResponse(**scope, status="INSUFFICIENT_EVIDENCE", message=" ".join(issues))

        interpretation, risk = await interpret(self.llm, facts)
        notes = list(issues)
        if any(f.name == "period_change_rate" for f in facts):
            notes.append("잠정 집계이며 전체 거래일의 수집 여부는 확인되지 않았습니다.")
        result = MarketAnalysis(
            facts=tuple(facts),
            interpretation=interpretation,
            risks=(risk,),
            uncertainties=tuple(notes),
        )
        if issues:
            error = failure or AgentError(
                code="INCOMPLETE_MARKET_DATA", detail=" ".join(issues), retryable=False
            )
            return MarketResponse(**scope, status="PARTIAL", result=result, error=error)
        return MarketResponse(**scope, status="SUCCESS", result=result)


async def analyze_market(
    context: AgentContext,
    *,
    client: SpringMarketClient,
    llm: LLMClient | None,
    horizon: Horizon = Horizon.RECENT,
    quote_only: bool = False,
) -> tuple[AgentContext, MarketResponse]:
    """Return the immutable context to pass to News and merge_analyses alongside the result."""
    context = AgentContext.model_validate(context)
    horizon = Horizon(horizon)
    tools = market_executor(client, context)
    failure = None
    if context.quote is None:
        outcome = await tools.run({"name": "get_quote", "arguments": {"symbol": context.symbol}})
        if outcome.result is not None:
            quote = QuoteOutput.model_validate(outcome.result).quote
            context = AgentContext.model_validate(context.model_copy(update={"quote": quote}))
            tools = market_executor(client, context)
        elif outcome.error:
            failure = outcome.error
            if outcome.status == "BLOCKED" or failure.code not in _RECOVERABLE:
                return context, MarketResponse(
                    run_id=context.run_id,
                    context_version=context.context_version,
                    symbol=context.symbol,
                    status=outcome.status,
                    error=failure,
                )
    if quote_only:
        facts = quote_facts(context.quote)
        result = (
            MarketAnalysis(
                facts=tuple(facts),
                interpretation="기준 시각에 확인한 현재가입니다.",
                risks=(),
                uncertainties=(),
            )
            if facts
            else None
        )
        response = MarketResponse(
            run_id=context.run_id,
            context_version=context.context_version,
            symbol=context.symbol,
            status="SUCCESS" if result else "FAILED" if failure else "NO_DATA",
            result=result,
            error=failure,
            message=None if result or failure else "검증된 현재가를 확인할 수 없습니다.",
        )
        if result is not None:
            result.check_context(context)
        return context, response
    if llm is None:
        raise ValueError("Market trend analysis requires a model")
    agent = MarketAnalysisAgent(llm=llm, tools=tools, horizon=horizon, quote_error=failure)
    return context, await agent.run(context)
