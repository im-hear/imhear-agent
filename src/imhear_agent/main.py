"""Internal paper agent HTTP boundary."""

import asyncio
import os
import secrets
from contextlib import AsyncExitStack
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import ValidationError

from imhear_agent.clients.market import MarketSettings, SpringMarketClient
from imhear_agent.clients.provider import ChatCompletionsClient
from imhear_agent.clients.settings import LLMSettings
from imhear_agent.schemas import AgentError, MarketResponse, NewsResponse
from imhear_agent.schemas.common import AgentRole, Symbol
from imhear_agent.tools.documents import news_executor
from imhear_agent.tools.executor import ScopedToolExecutor
from imhear_agent.tools.registry import ToolRegistry
from imhear_agent.workflows.intake import Question, build_context, classify
from imhear_agent.workflows.market.analysis import analyze_market
from imhear_agent.workflows.market.evidence import Horizon
from imhear_agent.workflows.market.reply import MarketReply, summarize
from imhear_agent.workflows.news import DocumentAgent
from imhear_agent.workflows.paper import QuestionResult, answer_question
from imhear_agent.workflows.paper_decision import PaperDecisionAgent
from imhear_agent.workflows.semantic_intent import route_question

app = FastAPI(title="imhear-agent", version="0.1.0")


def verify_token(agent_token: Annotated[str | None, Header()] = None) -> None:
    configured = os.environ.get("AGENT_INTERNAL_TOKEN")
    if not configured:
        raise HTTPException(status_code=503, detail="AGENT_NOT_CONFIGURED")
    if not agent_token or not secrets.compare_digest(agent_token.encode(), configured.encode()):
        raise HTTPException(status_code=401, detail="AGENT_UNAUTHORIZED")


@app.post("/internal/v1/questions", dependencies=[Depends(verify_token)])
async def submit_question(question: Question) -> QuestionResult:
    route = await route_question(question)
    if route.intent in {None, "NAVIGATE", "GUIDE"}:
        return QuestionResult(route=route)
    if route.intent in {"ORDER_DRAFT", "ANALYZED_DRAFT"}:
        return QuestionResult(
            route=route.model_copy(
                update={"message": route.message or "주문 화면에서 주문 조건을 확인해 주세요."}
            )
        )
    try:
        market_settings = None if route.intent == "NEWS" else MarketSettings.from_env()
        llm_settings = None if route.mode == "QUOTE" else LLMSettings.from_env()
    except (ValidationError, ValueError):
        raise HTTPException(status_code=503, detail="AGENT_NOT_CONFIGURED") from None
    async with AsyncExitStack() as stack:
        market = (
            await stack.enter_async_context(SpringMarketClient(market_settings))
            if market_settings
            else None
        )
        llm = (
            await stack.enter_async_context(ChatCompletionsClient(llm_settings))
            if llm_settings is not None
            else None
        )

        def timeout_result(response, context):
            return response(
                run_id=context.run_id,
                context_version=context.context_version,
                symbol=context.symbol,
                status="FAILED",
                error=AgentError(
                    code="UPSTREAM_TIMEOUT", detail="조회 시간이 초과됐어요.", retryable=False
                ),
            )

        async def market_step(context):
            try:
                async with asyncio.timeout(11 if route.intent != "MARKET" else 23):
                    return await analyze_market(
                        context,
                        client=market,
                        llm=llm,
                        horizon=route.horizon or Horizon.RECENT,
                        quote_only=route.mode == "QUOTE",
                    )
            except TimeoutError:
                return context, timeout_result(MarketResponse, context)

        async def news_step(context):
            try:
                async with asyncio.timeout(22 if route.intent == "NEWS" else 12):
                    return await DocumentAgent(llm=llm, tools=news_executor(context)).run(context)
            except TimeoutError:
                return timeout_result(NewsResponse, context)

        def decision_factory(context):
            if llm is None:
                raise RuntimeError("Decision requires a configured model")
            return PaperDecisionAgent(
                llm=llm,
                tools=ScopedToolExecutor(ToolRegistry(), AgentRole.DECISION, context.run_id),
            )

        return await answer_question(
            question,
            market_step=market_step,
            news_step=news_step,
            decision_factory=decision_factory,
            route=route,
        )


class MarketQuestion(Question):
    symbol: Symbol


@app.post("/internal/v1/market/analysis", dependencies=[Depends(verify_token)])
async def market_analysis(question: MarketQuestion) -> MarketReply:
    route = classify(question)
    if route.intent != "MARKET" or not route.horizon:
        return MarketReply(
            symbol=question.symbol,
            status="CLARIFY",
            answer=route.message or "한 종목의 최근 한 달, 3개월 또는 1년 흐름을 질문해 주세요.",
        )
    context = build_context(question, route)
    try:
        settings = MarketSettings.from_env()
        model = LLMSettings.from_env()
    except ValueError:
        raise HTTPException(503, "AGENT_NOT_CONFIGURED") from None
    try:
        async with (
            asyncio.timeout(25),
            SpringMarketClient(settings) as client,
            ChatCompletionsClient(model) as llm,
        ):
            pinned, result = await analyze_market(
                context, client=client, llm=llm, horizon=route.horizon
            )
            if result.status not in {"SUCCESS", "PARTIAL", "INSUFFICIENT_EVIDENCE", "NO_DATA"}:
                raise HTTPException(502, "MARKET_ANALYSIS_FAILED")
            return summarize(pinned, result, route.horizon)
    except TimeoutError:
        raise HTTPException(504, "MARKET_ANALYSIS_TIMEOUT") from None
    except ValueError:
        raise HTTPException(502, "INVALID_MARKET_RESULT") from None
