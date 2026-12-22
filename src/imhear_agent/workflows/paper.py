"""Orchestrate one request using server-owned dependencies."""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from uuid import uuid4

from imhear_agent.schemas import AgentContext, DecisionResponse, MarketResponse, NewsResponse
from imhear_agent.schemas.common import AgentRequest, Contract, Text
from imhear_agent.workflows.agent import DecisionAgent, merge_analyses
from imhear_agent.workflows.intake import Question, Route, classify

MarketStep = Callable[[AgentContext], Awaitable[tuple[AgentContext, MarketResponse]]]
NewsStep = Callable[[AgentContext], Awaitable[NewsResponse]]
DecisionFactory = Callable[[AgentContext], DecisionAgent]


class QuestionResult(Contract):
    route: Route
    run_id: Text | None = None
    market: MarketResponse | None = None
    news: NewsResponse | None = None
    decision: DecisionResponse | None = None


async def answer_question(
    question: Question,
    *,
    market_step: MarketStep,
    decision_factory: DecisionFactory,
    news_step: NewsStep | None = None,
) -> QuestionResult:
    route = classify(question)
    if route.symbol is None or route.intent is None:
        return QuestionResult(route=route)
    if route.intent in {"ORDER_DRAFT", "ANALYZED_DRAFT"}:
        return QuestionResult(
            route=route.model_copy(
                update={
                    "message": "주문 화면에서 모의계좌와 방향, 수량, 주문 방식을 확인해 주세요."
                }
            )
        )
    context = AgentContext(
        run_id=str(uuid4()),
        context_version="1",
        symbol=route.symbol,
        request=AgentRequest(query=question.query),
        intent=route.intent,
        cutoff_at=datetime.now(UTC),
    )
    market = None
    if route.intent != "NEWS":
        context, market = await market_step(context)
    news = None
    if route.intent != "MARKET":
        if news_step is None:
            news = NewsResponse(
                run_id=context.run_id,
                context_version=context.context_version,
                symbol=context.symbol,
                status="NO_DATA",
                message="뉴스·공시 근거를 확인할 수 없습니다.",
            )
        else:
            news = await news_step(context)
            context.check_scope(news)
    decision = None
    if route.intent == "DECISION" and market is not None and news is not None:
        request = merge_analyses(context, market=market, news=news)
        decision = await decision_factory(context).run(request)
    return QuestionResult(
        route=route,
        run_id=context.run_id,
        market=market,
        news=news,
        decision=decision,
    )
