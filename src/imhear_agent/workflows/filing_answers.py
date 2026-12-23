"""Facts from reviewed DART layouts. Never send source text to the ranking model."""

import json
import re
from datetime import date
from functools import lru_cache
from pathlib import Path

from imhear_agent.clients.documents import Hit

_DATE = r"(\d{4})년(\d{1,2})월(\d{1,2})일"
_NUMBER = r"([0-9]{1,3}(?:,[0-9]{3})*|[0-9]+)"
_TOTAL = re.compile(r"(?m)^계\n-\n" + r"\n".join([_NUMBER] * 4) + r"\n-$")


@lru_cache(maxsize=1)
def _names():
    entries = json.loads(Path(__file__).with_name("news_symbols.json").read_text())
    return {item["symbol"]: item["query"] for item in entries}


def _period(text, published):
    match = re.search("취득기간:" + _DATE + "부터" + _DATE + "까지", text)
    if not match:
        return None
    values = list(map(int, match.groups()))
    try:
        start, end = date(*values[:3]), date(*values[3:])
    except ValueError:
        return None
    if not start <= end <= published:
        return None
    year = "" if start.year == end.year else f"{end.year}년 "
    return f"{start.year}년 {start.month}월 {start.day}일부터 {year}{end.month}월 {end.day}일까지"


def explain(hit: Hit, query: str) -> tuple[str, int] | None:
    if hit.source != "opendart":
        return None
    first = hit.content if hit.ordinal == 0 else hit.opening
    text = "".join((first or "").split())
    name = _names().get(hit.symbol, hit.symbol)
    if not text or re.search("정정신고|기재정정|철회|취소", text):
        return None
    subject = re.sub(r"\s+", "", query)
    if re.search("유상증자|영업이익|공급계약|소송|합병|분할|매출|실적", subject):
        return None
    if re.search("배당기준일안내", text) and not re.search("자사주|자기주식", subject):
        year = re.search(r"(20[0-9]{2})회계연도결산배당기준일", text)
        if year and all(
            fragment in text
            for fragment in (
                "(변경전)-매결산기말(12.31)(변경후)-이사회에서정하는날",
                "이사회결의후공시할예정",
                "해당배당기준일에당사주식을보유한주주에게결산배당을지급할예정",
            )
        ):
            return (
                f"{name}의 {year[1]}년 결산배당 기준일은 12월 31일로 고정돼 있지 않아요. "
                "배당을 받으려면 이사회가 추후 공시하는 기준일에 주식을 보유해야 해요. "
                "이 안내만으로는 구체적인 기준일과 배당금을 확정할 수 없어요.",
                0,
            )
    if not text.startswith("자기주식취득결과보고서") or "배당" in subject:
        return None
    period = _period(text, hit.published_date)
    if not period or not all(
        part in text
        for part in ("3.취득내용(단위:원,주)", "1주당취득가액취득가액총액", "주문수량취득수량")
    ):
        return None
    total = hit.total_text or hit.content
    matches = _TOTAL.findall(total)
    if len(matches) != 1:
        return None
    ordered, actual, average, amount = (int(v.replace(",", "")) for v in matches[0])
    if (
        not 0 < actual <= ordered
        or average <= 0
        or amount <= 0
        or abs(amount - average * actual) > actual
    ):
        return None
    ordinal = hit.total_ordinal if hit.total_text else hit.ordinal
    if ordinal is None:
        return None
    return (
        f"{name}의 자사주 취득 결과예요. {period} 총 {actual:,}주를 매입했어요. "
        f"취득 금액은 총 {amount:,}원이고, 주당 평균 취득가는 {average:,}원이에요.",
        ordinal,
    )
