import asyncio

import pytest

from imhear_agent.clients.documents import sources_for
from imhear_agent.workflows.intake import Question, classify
from imhear_agent.workflows.semantic_intent import route_question


@pytest.mark.parametrize(
    ("text", "selected", "wanted"),
    [
        ("현대글로비스 배당기준일 변경 공시", None, "086280"),
        ("086280 최근 공시", None, "086280"),
        ("086280 뉴스와 공시 알려줘", None, "086280"),
        ("카카오뱅크 뉴스", None, "323410"),
        ("최근 뉴스 요약해 줘", "086280", "086280"),
        ("현대글로비스 뉴스", "005930", None),
        ("삼성전자와 현대글로비스 공시", None, None),
        ("999999 공시", None, None),
        ("없는기업 공시", "005930", None),
        ("삼성전자우 공시", None, None),
    ],
)
def test_target(text, selected, wanted):
    route = asyncio.run(route_question(Question(query=text, symbol=selected)))
    assert route.symbol == wanted
    assert route.intent == ("NEWS" if wanted else None)


def test_market_support_does_not_extend_trade_routes():
    assert classify(Question(query="현대글로비스 현재가")).intent == "MARKET"
    for q in ["현대글로비스 뉴스 보고 살까", "현대글로비스 1주 매수 초안"]:
        assert classify(Question(query=q)).intent is None
    assert sources_for("news") == ["wikinews", "policy"]
    assert sources_for("opendart") == ["opendart"]


def test_snapshot_names():
    from imhear_agent.workflows.news_symbols import master, news_symbol

    codes, names, _ = master()
    assert len(codes) >= 800
    for name, targets in names.items():
        if len(targets) == 1:
            assert news_symbol(name + " 뉴스", None) in targets
        else:
            assert news_symbol(name + " 뉴스", None) is None
