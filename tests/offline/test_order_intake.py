import pytest

from imhear_agent.workflows.intake import Question, classify


@pytest.mark.parametrize(
    ("query", "symbol"),
    [
        ("NAVER 2주 시장가 매수", "035420"),
        ("삼성전자 200000원 지정가 2주 매수 초안", "005930"),
        ("035420 185000원 지정가 2주 매도", "035420"),
    ],
)
def test_explicit_paper_order_routes_to_form(query, symbol):
    result = classify(Question(query=query))
    assert result.intent == "ORDER_DRAFT"
    assert result.symbol == symbol


@pytest.mark.parametrize(
    "query",
    [
        "NAVER 시장가 2주 매수하지 마",
        "NAVER 시장가 2주 매수 매도 초안",
        "NAVER 삼성전자 시장가 2주 매수",
        "NAVER 시장가 2주 매수할까",
    ],
)
def test_ambiguous_or_advisory_text_does_not_route_to_direct_draft(query):
    assert classify(Question(query=query)).intent != "ORDER_DRAFT"
