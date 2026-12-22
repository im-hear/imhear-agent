"""Internal paper agent HTTP boundary."""

import os
import secrets
from contextlib import AsyncExitStack
from typing import Annotated

from fastapi import FastAPI, Header, HTTPException
from pydantic import ValidationError

from imhear_agent.clients.market import MarketSettings, SpringMarketClient
from imhear_agent.clients.provider import ChatCompletionsClient
from imhear_agent.clients.settings import LLMSettings
from imhear_agent.schemas.common import AgentRole
from imhear_agent.tools.executor import ScopedToolExecutor
from imhear_agent.tools.registry import ToolRegistry
from imhear_agent.workflows.intake import Question, classify
from imhear_agent.workflows.market.analysis import analyze_market
from imhear_agent.workflows.market.evidence import Horizon
from imhear_agent.workflows.paper import QuestionResult, answer_question
from imhear_agent.workflows.paper_decision import PaperDecisionAgent

app = FastAPI(title="imhear-agent", version="0.1.0")


@app.post("/internal/v1/questions")
async def submit_question(
    question: Question, agent_token: Annotated[str | None, Header()] = None
) -> QuestionResult:
    configured = os.environ.get("AGENT_INTERNAL_TOKEN")
    if not configured:
        raise HTTPException(status_code=503, detail="AGENT_NOT_CONFIGURED")
    if not agent_token or not secrets.compare_digest(agent_token.encode(), configured.encode()):
        raise HTTPException(status_code=401, detail="AGENT_UNAUTHORIZED")
    route = classify(question)
    if route.intent is None:
        return QuestionResult(route=route)
    if route.intent in {"ORDER_DRAFT", "ANALYZED_DRAFT", "NEWS"}:
        return QuestionResult(
            route=route.model_copy(
                update={
                    "message": "주문 화면에서 주문 조건을 확인해 주세요."
                    if route.intent != "NEWS"
                    else "뉴스·공시 분석 연결을 기다리고 있어요.",
                }
            )
        )
    try:
        market_settings = MarketSettings.from_env()
        llm_settings = None if route.mode == "QUOTE" else LLMSettings.from_env()
    except (ValidationError, ValueError):
        raise HTTPException(status_code=503, detail="AGENT_NOT_CONFIGURED") from None
    async with AsyncExitStack() as stack:
        market = await stack.enter_async_context(SpringMarketClient(market_settings))
        llm = (
            await stack.enter_async_context(ChatCompletionsClient(llm_settings))
            if llm_settings is not None
            else None
        )

        async def market_step(context):
            return await analyze_market(
                context,
                client=market,
                llm=llm,
                horizon=route.horizon or Horizon.RECENT,
                quote_only=route.mode == "QUOTE",
            )

        def decision_factory(context):
            if llm is None:
                raise RuntimeError("Decision requires a configured model")
            return PaperDecisionAgent(
                llm=llm,
                tools=ScopedToolExecutor(ToolRegistry(), AgentRole.DECISION, context.run_id),
            )

        return await answer_question(
            question, market_step=market_step, decision_factory=decision_factory
        )
