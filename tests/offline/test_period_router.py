import pytest

from imhear_agent.workflows.intake import Question, build_context, classify


@pytest.mark.parametrize(
    "query,horizon",
    [
        ("삼성전자 최근 한 달 동안 주가 흐름은 어때?", "recent"),
        ("005930 3개월 분석", "quarter"),
        ("삼전 1년 차트", "year"),
        ("삼성전자 거래량 변화", "recent"),
        ("삼성전자 오늘 주가가 얼마나 변했어?", None),
    ],
)
def test_route(query, horizon):
    question = Question(query=query)
    route = classify(question)
    assert route.horizon == horizon
    assert route.mode == ("TREND" if horizon else "QUOTE")
    assert build_context(question, route).symbol == "005930"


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
