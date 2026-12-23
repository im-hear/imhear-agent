"""Reviewed investing explanations that do not need real-time market data."""

import re
from typing import Literal

EducationTopic = Literal["STOCKS", "ORDER_TYPES", "DIVIDENDS", "ETFS", "CHARTS", "RISK"]

EXPLANATIONS: dict[EducationTopic, str] = {
    "STOCKS": (
        "주식은 회사의 소유권을 잘게 나눈 지분이에요. "
        "사면 그 회사의 주주가 되고, 팔 때 가격이 살 때보다 높으면 차익을 얻을 수 있어요. "
        "가격이 내려가면 원금 손실이 생길 수 있고, 배당을 받는지는 회사가 정해요. "
        "처음이라면 ImHear에서 종목 하나를 찾아 현재가와 차트가 어떻게 다른지 살펴보세요."
    ),
    "ORDER_TYPES": (
        "시장가는 거래 가능한 가격으로 바로 체결을 시도하는 주문이에요. "
        "체결 가격은 화면에서 본 가격과 달라질 수 있어요. "
        "지정가는 내가 정한 가격 또는 더 유리한 가격에서만 체결돼요. "
        "그 조건의 상대 주문이 없으면 일부만 체결되거나 미체결로 남을 수 있어요."
    ),
    "DIVIDENDS": (
        "배당은 회사가 이익이나 배당 가능 재원을 주주에게 나눠 주는 일이에요. "
        "배당금과 기준일은 회사가 공시하고, 배당이 없거나 전보다 줄 수 있어요. "
        "배당을 볼 때는 주당 금액과 대상 기준일을 함께 확인해 보세요."
    ),
    "ETFS": (
        "ETF는 여러 자산에 묶어서 투자하는 펀드로, 거래소에서 주식처럼 사고팔 수 있어요. "
        "어떤 지수나 자산을 따라가는지, 보수와 손실 위험이 어떤지 살펴보세요. "
        "ETF도 가격이 떨어질 수 있어요."
    ),
    "CHARTS": (
        "차트는 가격과 거래량이 시간에 따라 어떻게 바뀌었는지 보여줘요. "
        "현재가는 한 시점의 가격이고, 차트는 여러 시점의 흐름을 보여줘요. "
        "ImHear에서는 종목 상세에서 구간을 골라 차트 흐름을 소리로도 들을 수 있어요."
    ),
    "RISK": (
        "주식은 회사 실적, 시장 상황, 수급 등에 따라 움직여요. "
        "과거 수익이나 차트 방향만으로 앞으로의 가격을 알 수 없어요. "
        "한 종목에 자금이 몰리는 위험과, 손실이 생겼을 때 감당할 수 있는 범위를 먼저 확인하세요."
    ),
}


def education_topic(text: str) -> EducationTopic | None:
    if re.search("주식에?대해알려|주식이뭐|주식이란|주식의기초|주식(?:을)?처음|주식기초", text):
        return "STOCKS"
    if re.search(
        "^(?:시장가[·와랑/]?지정가|지정가[·와랑/]?시장가)[?？]?$|"
        "(?:시장가.*지정가|지정가.*시장가).*(?:차이|비교|뭐|뜻|의미)|"
        "(?:시장가|지정가)(?:가|는)?(?:뭐|뜻|의미)",
        text,
    ):
        return "ORDER_TYPES"
    if re.search("배당이?뭐|배당이란|배당뜻|배당의미", text):
        return "DIVIDENDS"
    if re.search("etf가?뭐|etf란|etf뜻|etf의미", text):
        return "ETFS"
    if re.search("차트보는법|차트읽는법|차트듣기|차트를?소리로|차트가?뭐", text):
        return "CHARTS"
    if re.search("주식(투자)?(?:의)?위험|주식(?:에)?손실|원금손실", text):
        return "RISK"
    return None
