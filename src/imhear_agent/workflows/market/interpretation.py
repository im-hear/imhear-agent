"""Only checked market signals and reviewed risk descriptions can reach the caller."""

import json
from decimal import Decimal
from typing import Literal

from imhear_agent.clients.llm import LLMClient, LLMError, LLMErrorCode, LLMRequest, Message
from imhear_agent.schemas.analysis import MarketFact
from imhear_agent.schemas.common import Contract
from imhear_agent.workflows.persona import ROLE

Direction = Literal["UP", "DOWN", "FLAT", "UNKNOWN"]


class Reading(Contract):
    focus: Literal["DAILY", "PERIOD", "VOLUME", "DIVERGENCE"]
    risk: Literal["REVERSAL", "COVERAGE", "VOLUME"]


SYSTEM = (
    ROLE
    + """\n\n관측값과 검증된 방향을 종합해 가장 중요한 해석과 위험을 고른다.
focus는 제공된 focusOptions 중 하나만 선택한다. DAILY는 전일 대비, PERIOD는 기간 흐름,
VOLUME은 일평균 거래량 변화, DIVERGENCE는 두 가격 방향이 엇갈리는 상황이다.
risk는 riskOptions 중 하나만 선택한다. REVERSAL은 반전 가능성, COVERAGE는 표본 한계,
VOLUME은 거래량 해석의 한계다. 숫자나 매매 지시를 출력하지 말고 지정된 JSON으로만 답한다."""
)

_RISKS = {
    "REVERSAL": "관측된 가격 방향은 이후 거래에서 반전될 수 있습니다.",
    "COVERAGE": "수집된 표본이 전체 거래일을 대표하지 않을 수 있습니다.",
    "VOLUME": "거래량 변화만으로 가격 흐름이 이어질지 판단하기 어렵습니다.",
}


def _direction(value: int | Decimal | None) -> Direction:
    if value is None:
        return "UNKNOWN"
    return "UP" if value > 0 else "DOWN" if value < 0 else "FLAT"


async def interpret(llm: LLMClient, facts: list[MarketFact]) -> tuple[str, str]:
    values = {fact.name: fact.value for fact in facts}
    daily = _direction(int(values["change_amount"]) if "change_amount" in values else None)
    period = _direction(
        int(values["last_close"]) - int(values["first_close"]) if "last_close" in values else None
    )
    volume = _direction(
        Decimal(values["daily_volume_change_rate"])
        if "daily_volume_change_rate" in values
        else None
    )
    price_words = {"UP": "상승", "DOWN": "하락", "FLAT": "보합"}
    volume_words = {"UP": "증가", "DOWN": "감소", "FLAT": "변동 없음"}
    lines = {}
    risks = ["COVERAGE"]
    if daily != "UNKNOWN":
        lines["DAILY"] = f"현재가는 전일 종가 대비 {price_words[daily]}입니다."
    if period != "UNKNOWN":
        lines["PERIOD"] = f"기간 내 첫 관측 종가 대비 마지막 종가는 {price_words[period]}입니다."
    if {daily, period} == {"UP", "DOWN"}:
        lines["DIVERGENCE"] = "전일 대비 움직임과 기간 흐름이 엇갈립니다."
    if {daily, period}.intersection({"UP", "DOWN"}):
        risks.append("REVERSAL")
    if volume != "UNKNOWN":
        lines["VOLUME"] = f"첫 봉 대비 마지막 봉의 일평균 거래량은 {volume_words[volume]}입니다."
    if volume in {"UP", "DOWN"}:
        risks.append("VOLUME")

    evidence = dict(
        facts=values,
        daily=daily,
        period=period,
        volume=volume,
        focusOptions=list(lines),
        riskOptions=risks,
    )
    response = await llm.generate_structured(
        LLMRequest(
            messages=(
                Message(role="system", content=SYSTEM),
                Message(role="user", content=json.dumps(evidence)),
            )
        ),
        schema=Reading,
    )
    reading = response.result
    if reading.focus not in lines or reading.risk not in risks:
        raise LLMError(LLMErrorCode.INVALID_RESPONSE)
    lead = lines.pop(reading.focus)
    return " ".join([lead, *lines.values()]), _RISKS[reading.risk]
