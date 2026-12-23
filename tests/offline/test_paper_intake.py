import asyncio
from unittest.mock import AsyncMock, Mock

from imhear_agent.schemas import MarketResponse
from imhear_agent.workflows.intake import Question, classify
from imhear_agent.workflows.paper import answer_question
from imhear_agent.workflows.paper_decision import PaperDecisionAgent


def test_ambiguous_symbol_and_unconfirmed_trade_are_not_routed_to_drafts():
    assert classify(Question(query="삼성전자와 카카오 현재가")).intent is None
    assert classify(Question(query="삼성전자 매수 1주")).intent is None
    assert classify(Question(query="SK 하이닉스 현재가와 공시")).intent == "ANALYSIS"


def test_draft_intake_never_calls_market_or_trading():
    market = AsyncMock()
    result = asyncio.run(
        answer_question(
            Question(query="삼성전자 1주 매수 초안"),
            market_step=market,
            decision_factory=Mock(),
        )
    )
    assert result.route.intent == "ORDER_DRAFT"
    assert result.route.message
    market.assert_not_awaited()


def test_decision_stops_when_news_provider_is_unavailable():
    async def market(context):
        return context, MarketResponse(
            run_id=context.run_id,
            context_version=context.context_version,
            symbol=context.symbol,
            status="NO_DATA",
            message="시세가 없습니다.",
        )

    llm = Mock()

    def decision(context):
        return PaperDecisionAgent(llm=llm, tools=Mock(role="decision", run_id=context.run_id))

    result = asyncio.run(
        answer_question(
            Question(query="삼성전자 매수할까"), market_step=market, decision_factory=decision
        )
    )
    assert result.news is not None and result.news.status == "NO_DATA"
    assert result.decision is not None and result.decision.status == "NO_DATA"
    assert result.decision.result is None
    llm.generate_structured.assert_not_called()
