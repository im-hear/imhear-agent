import pytest

from imhear_agent.workflows.intake import Question, build_context, classify


@pytest.mark.parametrize(
    "query,horizon,symbol",
    [
        ("삼성전자 최근 한 달 동안 주가 흐름은 어때?", "recent", "005930"),
        ("005930 3개월 분석", "quarter", "005930"),
        ("삼전 1년 차트", "year", "005930"),
        ("086280 최근 한 달 흐름 알려줘", "recent", "086280"),
        ("현대글로비스 현재가", None, "086280"),
        ("삼성전자 거래량 변화", "recent", "005930"),
        ("삼성전자 오늘 주가가 얼마나 변했어?", None, "005930"),
    ],
)
def test_route(query, horizon, symbol):
    question = Question(query=query)
    route = classify(question)
    assert route.horizon == horizon
    assert route.mode == ("TREND" if horizon else "QUOTE")
    assert build_context(question, route).symbol == symbol


@pytest.mark.parametrize(
    "query",
    [
        "삼전 2개월 차트",
        "삼전 1년과 한 달",
        "삼성전자우 주가",
        "오늘 날씨",
        "삼전 1주 매수 방법",
        "카카오 3개월",
    ],
)
def test_unresolved(query):
    route = classify(Question(query=query, symbol="005930"))
    assert route.intent is None and route.message


def test_market_only_symbol_does_not_enable_order_or_decision_routes():
    assert classify(Question(query="086280 1주 매수 초안")).intent is None
    assert classify(Question(query="현대글로비스 뉴스 보고 살까")).intent is None
    assert classify(Question(query="999999 최근 한 달 흐름 알려줘")).intent is None
