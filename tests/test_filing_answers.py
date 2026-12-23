import asyncio
from unittest.mock import AsyncMock

from benchmarks.rag import CASES, corpus, evaluate

DIVIDEND = """배당기준일 안내
(변경 전) - 매 결산기말(12.31)
(변경 후) - 이사회에서 정하는 날
2027 회계연도 결산 배당기준일을 향후 이사회 결의 후 공시할 예정이며,
해당 배당기준일에 당사 주식을 보유한 주주에게 결산배당을 지급할 예정입니다."""
OPENING = """자기주식취득결과보고서
나. 취득기간 : 2026년 3월 1일 부터 2026년 4월 2일 까지
3. 취득내용 (단위 : 원, 주)
일 자 종 류 수 량 1주당취득가액 취득가액총 액
매수위탁 증권회사 주문수량 취득수량"""
TOTAL = "계\n-\n1,050\n1,000\n2,000\n2,000,000\n-"


def test_dividend_not_buyback():
    from imhear_agent.workflows.filing_answers import explain

    hit = next(corpus()).model_copy(update={"content": DIVIDEND})
    answer = explain(hit, "배당 공시")[0]
    assert "2027" in answer and "12월 31일" in answer and "이사회" in answer
    assert "자사주" not in answer and "배당금" in answer
    assert explain(hit, "자사주 공시") is None
    assert (
        explain(hit.model_copy(update={"content": DIVIDEND.replace("예정", "취소")}), "배당 공시")
        is None
    )


def test_acquired_not_ordered_and_total_cited():
    from imhear_agent.workflows.filing_answers import explain

    hit = list(corpus())[1].model_copy(
        update={
            "opening": OPENING,
            "ordinal": 1,
            "content": "일별 거래",
            "total_text": TOTAL,
            "total_ordinal": 3,
        }
    )
    answer, ordinal = explain(hit, "공시")
    assert ordinal == 3 and "1,000주" in answer and "1,050" not in answer
    assert "2,000,000원" in answer and "3월 1일" in answer
    assert explain(hit, "배당 공시") is None
    assert (
        explain(hit.model_copy(update={"opening": OPENING.replace("원, 주", "백만원, 주")}), "공시")
        is None
    )
    assert (
        explain(
            hit.model_copy(update={"total_text": TOTAL.replace("2,000,000", "9,000,000")}), "공시"
        )
        is None
    )
    report = asyncio.run(evaluate(CASES[1:2], AsyncMock(return_value=[hit])))
    assert report["passed"]
