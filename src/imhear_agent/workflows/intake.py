"""Conservative routing of explicit Korean requests for one supported symbol."""

import re
import unicodedata
from typing import Literal

from pydantic import Field

from imhear_agent.schemas.common import Contract, Symbol

Intent = Literal["MARKET", "NEWS", "ANALYSIS", "DECISION", "ORDER_DRAFT", "ANALYZED_DRAFT"]
ALIASES = {
    "005930": ("삼성전자", "삼전"),
    "000660": ("sk하이닉스", "하이닉스"),
    "035420": ("네이버", "naver"),
    "005380": ("현대차", "현대자동차"),
    "035720": ("카카오",),
    "373220": ("lg에너지솔루션", "엘지에너지솔루션", "lg엔솔"),
}


class Question(Contract):
    query: str = Field(min_length=1, max_length=500, repr=False)
    symbol: Symbol | None = None


class Route(Contract):
    intent: Intent | None = None
    symbol: Symbol | None = None
    message: str | None = None


def classify(question: Question) -> Route:
    query = unicodedata.normalize("NFKC", question.query).casefold()
    compact = re.sub(r"\s+", "", query)
    codes = set(re.findall(r"(?<![0-9])[0-9a-z]{6}(?![0-9])", query))
    symbols = set(re.findall(r"(?<![0-9])[0-9]{6}(?![0-9])", query))
    for symbol, aliases in ALIASES.items():
        if symbol in codes or any(alias in compact for alias in aliases):
            symbols.add(symbol)
    if question.symbol:
        symbols.add(question.symbol)
    if len(symbols) != 1 or not symbols.issubset(ALIASES):
        return Route(message="지원하는 국내 종목을 한 개 지정해 주세요.")
    symbol = next(iter(symbols))
    news = any(word in compact for word in ("뉴스", "기사", "공시"))
    market = any(word in compact for word in ("현재가", "주가", "차트", "시세", "등락"))
    decision = any(word in compact for word in ("판단", "살까", "팔까", "매수할까", "매도할까"))
    if "초안" in compact and ("매수" in compact or "매도" in compact):
        # This only routes to the form. Free text never supplies order terms.
        return Route(intent="ANALYZED_DRAFT" if decision else "ORDER_DRAFT", symbol=symbol)
    if decision:
        return Route(intent="DECISION", symbol=symbol)
    if news or market or "분석" in compact:
        intent = "ANALYSIS" if news and market else "NEWS" if news else "MARKET"
        return Route(intent=intent, symbol=symbol)
    return Route(
        symbol=symbol, message="시세, 뉴스·공시, 판단 또는 주문 초안 중 어떤 작업을 원하시나요?"
    )
